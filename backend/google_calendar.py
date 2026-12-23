"""Google OAuth 2.0 authentication and Google Calendar REST API v3 client."""

from __future__ import annotations

import logging
import secrets
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

import httpx

from backend.config import settings
from backend.db import get_conn, utc_now_iso
from backend.importers.ics_importer import match_event_to_effect

logger = logging.getLogger(__name__)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_CALENDAR_API = "https://www.googleapis.com/calendar/v3"
GOOGLE_SCOPES = "https://www.googleapis.com/auth/calendar"


def get_google_oauth_row() -> dict[str, Any]:
    """Load the singleton google_oauth_config row from SQLite."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM google_oauth_config WHERE id = 1").fetchone()
        if not row:
            now = utc_now_iso()
            conn.execute(
                """
                INSERT INTO google_oauth_config (id, client_id, client_secret, redirect_uri, updated_at)
                VALUES (1, ?, ?, ?, ?)
                """,
                (settings.google_client_id, settings.google_client_secret, settings.google_redirect_uri, now),
            )
            row = conn.execute("SELECT * FROM google_oauth_config WHERE id = 1").fetchone()
        return dict(row)


def get_google_oauth_status(default_redirect_uri: str = "") -> dict[str, Any]:
    """Return safe OAuth configuration and connection status for the frontend."""
    row = get_google_oauth_row()
    client_id = (row.get("client_id") or settings.google_client_id or "").strip()
    client_secret = (row.get("client_secret") or settings.google_client_secret or "").strip()
    redirect_uri = (row.get("redirect_uri") or settings.google_redirect_uri or default_redirect_uri).strip()
    connected = bool(row.get("refresh_token") or row.get("access_token"))
    return {
        "configured": bool(client_id and client_secret),
        "connected": connected,
        "account_email": row.get("account_email"),
        "client_id": client_id,
        "has_client_secret": bool(client_secret),
        "redirect_uri": redirect_uri,
    }


def save_google_oauth_config(client_id: str, client_secret: str = "", redirect_uri: str = "") -> dict[str, Any]:
    """Persist Google OAuth client credentials (preserving existing secret if left blank)."""
    existing = get_google_oauth_row()
    final_secret = client_secret.strip() if client_secret.strip() else (existing.get("client_secret") or "")
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE google_oauth_config
            SET client_id = ?, client_secret = ?, redirect_uri = ?, updated_at = ?
            WHERE id = 1
            """,
            (client_id.strip(), final_secret, redirect_uri.strip(), utc_now_iso()),
        )
    return get_google_oauth_status()


def disconnect_google_oauth() -> None:
    """Clear stored Google OAuth tokens and account email."""
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE google_oauth_config
            SET access_token = NULL, refresh_token = NULL, token_expires_at = NULL,
                account_email = NULL, oauth_state = NULL, updated_at = ?
            WHERE id = 1
            """,
            (utc_now_iso(),),
        )


def build_google_auth_url(fallback_redirect_uri: str) -> tuple[str, str]:
    """Generate the Google OAuth 2.0 consent URL and store a CSRF state token."""
    row = get_google_oauth_row()
    client_id = (row.get("client_id") or settings.google_client_id or "").strip()
    client_secret = (row.get("client_secret") or settings.google_client_secret or "").strip()
    if not client_id or not client_secret:
        raise ValueError("Google OAuth Client ID and Client Secret must be configured first.")

    redirect_uri = (row.get("redirect_uri") or settings.google_redirect_uri or fallback_redirect_uri).strip()
    state = secrets.token_urlsafe(24)

    with get_conn() as conn:
        conn.execute(
            "UPDATE google_oauth_config SET oauth_state = ?, updated_at = ? WHERE id = 1",
            (state, utc_now_iso()),
        )

    params = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": GOOGLE_SCOPES,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
    )
    return f"{GOOGLE_AUTH_URL}?{params}", redirect_uri


async def exchange_google_auth_code(code: str, state: str, fallback_redirect_uri: str) -> dict[str, Any]:
    """Exchange an OAuth authorization code for access/refresh tokens and fetch account email."""
    row = get_google_oauth_row()
    expected_state = row.get("oauth_state")
    if not expected_state or not secrets.compare_digest(expected_state, state):
        raise ValueError("Invalid OAuth state token. Please start Sign in with Google again.")

    client_id = (row.get("client_id") or settings.google_client_id or "").strip()
    client_secret = (row.get("client_secret") or settings.google_client_secret or "").strip()
    redirect_uri = (row.get("redirect_uri") or settings.google_redirect_uri or fallback_redirect_uri).strip()

    async with httpx.AsyncClient(timeout=settings.http_timeout) as client:
        token_resp = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        if token_resp.status_code >= 400:
            raise ValueError(f"Google token exchange failed ({token_resp.status_code}): {token_resp.text}")
        token_data = token_resp.json()

        access_token = token_data["access_token"]
        refresh_token = token_data.get("refresh_token") or row.get("refresh_token")
        expires_in = int(token_data.get("expires_in", 3600))
        expires_at = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat()

        # Fetch primary calendar metadata to identify the connected Google account email
        account_email = row.get("account_email")
        try:
            cal_resp = await client.get(
                f"{GOOGLE_CALENDAR_API}/users/me/calendarList/primary",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if cal_resp.status_code == 200:
                account_email = cal_resp.json().get("id") or account_email
        except Exception:
            logger.debug("Could not fetch primary calendar email", exc_info=True)

    with get_conn() as conn:
        conn.execute(
            """
            UPDATE google_oauth_config
            SET access_token = ?, refresh_token = ?, token_expires_at = ?,
                account_email = ?, oauth_state = NULL, updated_at = ?
            WHERE id = 1
            """,
            (access_token, refresh_token, expires_at, account_email, utc_now_iso()),
        )

    return get_google_oauth_status()


async def get_valid_access_token() -> str:
    """Return a non-expired Google OAuth access token, refreshing it automatically if needed."""
    row = get_google_oauth_row()
    access_token = row.get("access_token")
    refresh_token = row.get("refresh_token")
    expires_at_raw = row.get("token_expires_at")

    if not access_token and not refresh_token:
        raise ValueError("Google Calendar is not connected. Sign in with Google first.")

    needs_refresh = False
    if not access_token:
        needs_refresh = True
    elif expires_at_raw:
        try:
            exp_dt = datetime.fromisoformat(expires_at_raw)
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) >= exp_dt - timedelta(seconds=60):
                needs_refresh = True
        except ValueError:
            needs_refresh = True

    if not needs_refresh and access_token:
        return access_token

    if not refresh_token:
        raise ValueError("Google OAuth token expired and no refresh token is available. Please reconnect.")

    client_id = (row.get("client_id") or settings.google_client_id or "").strip()
    client_secret = (row.get("client_secret") or settings.google_client_secret or "").strip()

    async with httpx.AsyncClient(timeout=settings.http_timeout) as client:
        resp = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
        if resp.status_code >= 400:
            raise ValueError(f"Failed to refresh Google token ({resp.status_code}): {resp.text}")
        data = resp.json()

    new_token = data["access_token"]
    expires_in = int(data.get("expires_in", 3600))
    new_expires_at = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat()

    with get_conn() as conn:
        conn.execute(
            """
            UPDATE google_oauth_config
            SET access_token = ?, token_expires_at = ?, updated_at = ?
            WHERE id = 1
            """,
            (new_token, new_expires_at, utc_now_iso()),
        )
    return new_token


async def list_google_calendars() -> list[dict[str, Any]]:
    """List calendars accessible to the connected Google account."""
    token = await get_valid_access_token()
    async with httpx.AsyncClient(timeout=settings.http_timeout) as client:
        resp = await client.get(
            f"{GOOGLE_CALENDAR_API}/users/me/calendarList",
            headers={"Authorization": f"Bearer {token}"},
        )
        resp.raise_for_status()
        items = resp.json().get("items", [])

    calendars: list[dict[str, Any]] = []
    for item in items:
        calendars.append(
            {
                "id": item.get("id", ""),
                "summary": item.get("summaryOverride") or item.get("summary") or item.get("id", "Untitled"),
                "description": item.get("description", ""),
                "primary": bool(item.get("primary", False)),
                "access_role": item.get("accessRole", "reader"),
                "background_color": item.get("backgroundColor"),
            }
        )
    return calendars


async def create_wled_google_calendar(summary: str = "WLED Lights", tz_name: str = "America/Boise") -> dict[str, Any]:
    """Create a dedicated secondary calendar in the user's Google account."""
    token = await get_valid_access_token()
    async with httpx.AsyncClient(timeout=settings.http_timeout) as client:
        resp = await client.post(
            f"{GOOGLE_CALENDAR_API}/calendars",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "summary": summary,
                "description": "Dedicated WLED lighting schedule managed by WLED Calendar.",
                "timeZone": tz_name,
            },
        )
        resp.raise_for_status()
        data = resp.json()
    return {
        "id": data["id"],
        "summary": data.get("summary", summary),
        "timezone": data.get("timeZone", tz_name),
    }


def _parse_google_event_item(
    item: dict[str, Any],
    tz: ZoneInfo,
    effects: list[dict[str, Any]],
    keyword_overrides: dict[str, int] | None,
    match_titles_directly: bool,
) -> dict[str, Any] | None:
    """Normalize a Google Calendar API event resource into our calendar_events format."""
    if item.get("status") == "cancelled":
        return None
    start_obj = item.get("start") or {}
    end_obj = item.get("end") or {}

    summary = item.get("summary") or "Untitled Event"
    description = item.get("description") or ""
    uid = item.get("id") or item.get("iCalUID") or ""

    if "date" in start_obj:
        is_all_day = True
        start_d = date.fromisoformat(start_obj["date"])
        end_d = date.fromisoformat(end_obj["date"]) if "date" in end_obj else start_d + timedelta(days=1)
        start_dt = datetime.combine(start_d, time.min, tzinfo=tz)
        end_dt = datetime.combine(end_d, time.min, tzinfo=tz)
    elif "dateTime" in start_obj:
        is_all_day = False
        raw_start = datetime.fromisoformat(start_obj["dateTime"].replace("Z", "+00:00"))
        start_dt = raw_start.astimezone(tz) if raw_start.tzinfo else raw_start.replace(tzinfo=tz)
        if "dateTime" in end_obj:
            raw_end = datetime.fromisoformat(end_obj["dateTime"].replace("Z", "+00:00"))
            end_dt = raw_end.astimezone(tz) if raw_end.tzinfo else raw_end.replace(tzinfo=tz)
        else:
            end_dt = start_dt + timedelta(hours=1)
    else:
        return None

    matched_id, match_source = match_event_to_effect(
        summary=summary,
        description=description,
        effects=effects,
        keyword_overrides=keyword_overrides,
        match_titles_directly=match_titles_directly,
    )

    return {
        "uid": uid or f"{summary}-{start_dt.isoformat()}",
        "summary": summary,
        "description": description,
        "start_dt": start_dt.isoformat(),
        "end_dt": end_dt.isoformat(),
        "is_all_day": is_all_day,
        "matched_effect_id": matched_id,
        "match_source": match_source,
    }


async def fetch_google_calendar_events(
    calendar_id: str,
    tz_name: str,
    effects: list[dict[str, Any]],
    keyword_overrides: dict[str, int] | None = None,
    match_titles_directly: bool = False,
    window_days_back: int = 30,
    window_days_forward: int = 365,
) -> list[dict[str, Any]]:
    """Fetch expanded events from a Google Calendar via OAuth REST API v3."""
    token = await get_valid_access_token()
    tz = ZoneInfo(tz_name)
    now_utc = datetime.now(timezone.utc)
    time_min = (now_utc - timedelta(days=window_days_back)).isoformat()
    time_max = (now_utc + timedelta(days=window_days_forward)).isoformat()

    encoded_cal_id = quote(calendar_id, safe="")
    parsed: list[dict[str, Any]] = []
    page_token: str | None = None

    async with httpx.AsyncClient(timeout=settings.http_timeout) as client:
        while True:
            params: dict[str, Any] = {
                "singleEvents": "true",
                "orderBy": "startTime",
                "timeMin": time_min,
                "timeMax": time_max,
                "maxResults": 2500,
            }
            if page_token:
                params["pageToken"] = page_token
            resp = await client.get(
                f"{GOOGLE_CALENDAR_API}/calendars/{encoded_cal_id}/events",
                headers={"Authorization": f"Bearer {token}"},
                params=params,
            )
            resp.raise_for_status()
            payload = resp.json()
            for item in payload.get("items", []):
                ev = _parse_google_event_item(
                    item=item,
                    tz=tz,
                    effects=effects,
                    keyword_overrides=keyword_overrides,
                    match_titles_directly=match_titles_directly,
                )
                if ev is not None:
                    parsed.append(ev)

            page_token = payload.get("nextPageToken")
            if not page_token:
                break

    return parsed


def get_two_way_target_calendar() -> str | None:
    """Return the google_calendar_id of the active two-way sync OAuth feed, if any."""
    with get_conn() as conn:
        oauth_row = conn.execute("SELECT refresh_token, access_token FROM google_oauth_config WHERE id = 1").fetchone()
        if not oauth_row or not (oauth_row["refresh_token"] or oauth_row["access_token"]):
            return None
        feed = conn.execute(
            """
            SELECT google_calendar_id
            FROM ics_feeds
            WHERE feed_type = 'google_oauth'
              AND enabled = 1
              AND two_way_sync = 1
              AND google_calendar_id IS NOT NULL
            ORDER BY id DESC
            LIMIT 1
            """
        ).fetchone()
        return feed["google_calendar_id"] if feed else None


async def push_date_rule_to_google_calendar(
    calendar_id: str,
    start_date: str,
    effect_name: str,
    trigger_type: str,
    trigger_time: str | None,
    tz_name: str,
    existing_event_id: str | None = None,
) -> str:
    """Create or update a Google Calendar event representing a WLED date override."""
    token = await get_valid_access_token()
    encoded_cal_id = quote(calendar_id, safe="")
    tz = ZoneInfo(tz_name)
    d = date.fromisoformat(start_date)

    description = f"[wled: {effect_name}]\nScheduled by WLED Calendar ({trigger_type}"
    if trigger_type == "fixed_time" and trigger_time:
        description += f" @ {trigger_time}"
    description += ")"

    if trigger_type == "fixed_time" and trigger_time:
        hh, mm = (int(p) for p in trigger_time.split(":")[:2])
        start_dt = datetime.combine(d, time(hh, mm), tzinfo=tz)
        end_dt = start_dt + timedelta(hours=2)
        event_body: dict[str, Any] = {
            "summary": effect_name,
            "description": description,
            "start": {"dateTime": start_dt.isoformat(), "timeZone": tz_name},
            "end": {"dateTime": end_dt.isoformat(), "timeZone": tz_name},
        }
    else:
        next_day = (d + timedelta(days=1)).isoformat()
        event_body = {
            "summary": effect_name,
            "description": description,
            "start": {"date": start_date},
            "end": {"date": next_day},
        }

    async with httpx.AsyncClient(timeout=settings.http_timeout) as client:
        if existing_event_id:
            encoded_ev_id = quote(existing_event_id, safe="")
            resp = await client.patch(
                f"{GOOGLE_CALENDAR_API}/calendars/{encoded_cal_id}/events/{encoded_ev_id}",
                headers={"Authorization": f"Bearer {token}"},
                json=event_body,
            )
            if resp.status_code == 404:
                # Event was deleted on Google side; recreate it
                resp = await client.post(
                    f"{GOOGLE_CALENDAR_API}/calendars/{encoded_cal_id}/events",
                    headers={"Authorization": f"Bearer {token}"},
                    json=event_body,
                )
        else:
            resp = await client.post(
                f"{GOOGLE_CALENDAR_API}/calendars/{encoded_cal_id}/events",
                headers={"Authorization": f"Bearer {token}"},
                json=event_body,
            )
        resp.raise_for_status()
        return resp.json()["id"]


async def delete_google_calendar_event(calendar_id: str, event_id: str) -> None:
    """Delete an event from Google Calendar (ignoring 404/410 if already gone)."""
    token = await get_valid_access_token()
    encoded_cal_id = quote(calendar_id, safe="")
    encoded_ev_id = quote(event_id, safe="")
    async with httpx.AsyncClient(timeout=settings.http_timeout) as client:
        resp = await client.delete(
            f"{GOOGLE_CALENDAR_API}/calendars/{encoded_cal_id}/events/{encoded_ev_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        if resp.status_code not in (200, 204, 404, 410):
            resp.raise_for_status()
