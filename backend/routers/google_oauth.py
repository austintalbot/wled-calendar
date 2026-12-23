"""Google OAuth 2.0 connection, calendar picker, and dedicated calendar creation endpoints."""

from __future__ import annotations

import json
import logging
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from backend.db import get_conn, get_controller_profile, row_to_effect, row_to_feed, utc_now_iso
from backend.google_calendar import (
    build_google_auth_url,
    create_wled_google_calendar,
    disconnect_google_oauth,
    exchange_google_auth_code,
    get_google_oauth_status,
    list_google_calendars,
    save_google_oauth_config,
)
from backend.models import GoogleCalendarConnectRequest, GoogleOAuthConfigUpdate
from backend.scheduler import refresh_daily_jobs, sync_single_feed

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/google", tags=["google_oauth"])


def _infer_callback_uri(request: Request) -> str:
    """Derive the OAuth callback URL from the incoming request origin."""
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}/api/google/callback"


@router.get("/status")
def google_status(request: Request) -> dict[str, Any]:
    """Return Google OAuth configuration and connection status."""
    return get_google_oauth_status(default_redirect_uri=_infer_callback_uri(request))


@router.put("/config")
def update_google_config(body: GoogleOAuthConfigUpdate, request: Request) -> dict[str, Any]:
    """Save Google Cloud OAuth 2.0 Client ID and Client Secret."""
    status = save_google_oauth_config(
        client_id=body.client_id,
        client_secret=body.client_secret,
        redirect_uri=body.redirect_uri,
    )
    if not status["redirect_uri"]:
        status["redirect_uri"] = _infer_callback_uri(request)
    return status


@router.get("/auth-url")
def get_auth_url(request: Request) -> dict[str, str]:
    """Build the Google OAuth 2.0 consent URL."""
    try:
        url, redirect_uri = build_google_auth_url(_infer_callback_uri(request))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"url": url, "redirect_uri": redirect_uri}


@router.get("/callback")
async def google_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """Handle Google OAuth 2.0 redirect, store tokens, and return to the web UI."""
    if error:
        return RedirectResponse(url=f"/?google_auth=error&reason={quote(error)}")
    if not code or not state:
        return RedirectResponse(url="/?google_auth=error&reason=missing_code_or_state")

    try:
        await exchange_google_auth_code(
            code=code,
            state=state,
            fallback_redirect_uri=_infer_callback_uri(request),
        )
    except Exception as exc:
        logger.exception("Google OAuth callback failed")
        return RedirectResponse(url=f"/?google_auth=error&reason={quote(str(exc)[:180])}")

    return RedirectResponse(url="/?google_auth=success")


@router.post("/disconnect")
def google_disconnect() -> dict[str, bool]:
    """Disconnect Google OAuth and clear stored tokens."""
    disconnect_google_oauth()
    return {"disconnected": True}


@router.get("/calendars")
async def google_list_calendars() -> dict[str, Any]:
    """List calendars from the user's connected Google account, flagging already-connected feeds."""
    try:
        calendars = await list_google_calendars()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to list Google Calendars: {exc}") from exc

    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, google_calendar_id, two_way_sync FROM ics_feeds WHERE feed_type = 'google_oauth'"
        ).fetchall()
    connected_map = {r["google_calendar_id"]: {"feed_id": r["id"], "two_way_sync": bool(r["two_way_sync"])} for r in rows}

    for cal in calendars:
        info = connected_map.get(cal["id"])
        cal["connected"] = info is not None
        cal["feed_id"] = info["feed_id"] if info else None
        cal["two_way_sync"] = info["two_way_sync"] if info else False

    return {"calendars": calendars}


@router.post("/calendars/connect")
async def google_connect_calendar(body: GoogleCalendarConnectRequest) -> dict[str, Any]:
    """Connect a selected Google Calendar as a synced feed (with optional two-way sync)."""
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT * FROM ics_feeds WHERE feed_type = 'google_oauth' AND google_calendar_id = ?",
            (body.google_calendar_id,),
        ).fetchone()

        if body.two_way_sync:
            # Ensure only one feed is the primary two-way push target
            conn.execute("UPDATE ics_feeds SET two_way_sync = 0 WHERE feed_type = 'google_oauth'")

        if existing:
            conn.execute(
                """
                UPDATE ics_feeds
                SET name = ?, sync_interval_minutes = ?, match_titles_directly = ?,
                    two_way_sync = ?, enabled = 1
                WHERE id = ?
                """,
                (
                    body.name,
                    body.sync_interval_minutes,
                    1 if body.match_titles_directly else 0,
                    1 if body.two_way_sync else 0,
                    existing["id"],
                ),
            )
            feed_id = existing["id"]
        else:
            cur = conn.execute(
                """
                INSERT INTO ics_feeds (
                    name, feed_type, url, sync_interval_minutes, auto_map_keywords_json,
                    match_titles_directly, google_calendar_id, two_way_sync, enabled, created_at
                ) VALUES (?, 'google_oauth', '', ?, '{}', ?, ?, ?, 1, ?)
                """,
                (
                    body.name,
                    body.sync_interval_minutes,
                    1 if body.match_titles_directly else 0,
                    body.google_calendar_id,
                    1 if body.two_way_sync else 0,
                    utc_now_iso(),
                ),
            )
            feed_id = cur.lastrowid

        feed = row_to_feed(conn.execute("SELECT * FROM ics_feeds WHERE id = ?", (feed_id,)).fetchone())
        effects = [row_to_effect(r) for r in conn.execute("SELECT * FROM effects").fetchall()]

    profile = get_controller_profile()
    try:
        synced_count, matched_count = await sync_single_feed(feed, profile, effects)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Connected calendar but initial sync failed: {exc}") from exc

    refresh_daily_jobs()
    with get_conn() as conn:
        feed = row_to_feed(conn.execute("SELECT * FROM ics_feeds WHERE id = ?", (feed_id,)).fetchone())
    return {"feed": feed, "synced_events": synced_count, "matched_events": matched_count}


@router.post("/calendars/create-wled")
async def google_create_wled_calendar() -> dict[str, Any]:
    """Create a dedicated 'WLED Lights' calendar in Google Calendar and connect it with 2-way sync."""
    profile = get_controller_profile()
    try:
        created = await create_wled_google_calendar(summary="WLED Lights", tz_name=profile.timezone)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to create Google Calendar: {exc}") from exc

    connect_req = GoogleCalendarConnectRequest(
        google_calendar_id=created["id"],
        name=created["summary"],
        sync_interval_minutes=5,
        match_titles_directly=True,
        two_way_sync=True,
    )
    return await google_connect_calendar(connect_req)
