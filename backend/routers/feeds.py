"""ICS / Google Calendar feed management, keyword mapping, and sync endpoints."""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.db import get_conn, get_controller_profile, row_to_effect, row_to_feed, utc_now_iso
from backend.importers.safe_http import validate_url_syntax
from backend.models import FeedCreate, FeedKeywordMapRequest, FeedUpdate
from backend.scheduler import refresh_daily_jobs, rematch_feed_events, sync_single_feed

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/feeds", tags=["feeds"])


@router.get("")
def list_feeds() -> dict[str, Any]:
    """List configured Google Calendar and ICS holiday feeds."""
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM ics_feeds ORDER BY id DESC").fetchall()
    return {"feeds": [row_to_feed(r) for r in rows]}


@router.post("")
def create_feed(body: FeedCreate) -> dict[str, Any]:
    """Add a new Google Calendar Secret iCal URL, ICS holiday feed, or OAuth feed."""
    cleaned_url = body.url.strip()
    if body.feed_type != "google_oauth":
        if len(cleaned_url) < 8:
            raise HTTPException(status_code=422, detail="A valid ICS / iCal URL is required.")
        try:
            cleaned_url = validate_url_syntax(cleaned_url)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    with get_conn() as conn:
        if body.two_way_sync and body.feed_type == "google_oauth":
            conn.execute("UPDATE ics_feeds SET two_way_sync = 0 WHERE feed_type = 'google_oauth'")

        cur = conn.execute(
            """
            INSERT INTO ics_feeds (
                name, feed_type, url, sync_interval_minutes,
                auto_map_keywords_json, match_titles_directly,
                google_calendar_id, two_way_sync, enabled, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                body.name,
                body.feed_type,
                body.url.strip(),
                body.sync_interval_minutes,
                json.dumps(body.auto_map_keywords),
                1 if body.match_titles_directly else 0,
                body.google_calendar_id,
                1 if body.two_way_sync else 0,
                1 if body.enabled else 0,
                utc_now_iso(),
            ),
        )
        row = conn.execute("SELECT * FROM ics_feeds WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {"feed": row_to_feed(row)}


@router.put("/{feed_id}")
def update_feed(feed_id: int, body: FeedUpdate) -> dict[str, Any]:
    """Update a feed's settings, keyword mappings, or matching mode and re-match cached events."""
    with get_conn() as conn:
        existing_row = conn.execute("SELECT * FROM ics_feeds WHERE id = ?", (feed_id,)).fetchone()
        if not existing_row:
            raise HTTPException(status_code=404, detail="Feed not found")
        existing = row_to_feed(existing_row)

        name = body.name if body.name is not None else existing["name"]
        if body.url is not None:
            url = body.url.strip()
            if existing["feed_type"] != "google_oauth":
                try:
                    url = validate_url_syntax(url)
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
        else:
            url = existing["url"]
        interval = body.sync_interval_minutes if body.sync_interval_minutes is not None else existing["sync_interval_minutes"]
        keywords = body.auto_map_keywords if body.auto_map_keywords is not None else existing["auto_map_keywords"]
        match_titles = body.match_titles_directly if body.match_titles_directly is not None else existing["match_titles_directly"]
        two_way = body.two_way_sync if body.two_way_sync is not None else existing["two_way_sync"]
        enabled = body.enabled if body.enabled is not None else existing["enabled"]

        if two_way and existing["feed_type"] == "google_oauth":
            conn.execute("UPDATE ics_feeds SET two_way_sync = 0 WHERE feed_type = 'google_oauth' AND id != ?", (feed_id,))

        conn.execute(
            """
            UPDATE ics_feeds
            SET name = ?, url = ?, sync_interval_minutes = ?, auto_map_keywords_json = ?,
                match_titles_directly = ?, two_way_sync = ?, enabled = ?
            WHERE id = ?
            """,
            (
                name,
                url,
                interval,
                json.dumps(keywords),
                1 if match_titles else 0,
                1 if two_way else 0,
                1 if enabled else 0,
                feed_id,
            ),
        )
        updated_row = conn.execute("SELECT * FROM ics_feeds WHERE id = ?", (feed_id,)).fetchone()

    total_events, matched_events = rematch_feed_events(feed_id)
    return {"feed": row_to_feed(updated_row), "total_events": total_events, "matched_events": matched_events}


@router.post("/{feed_id}/map-keyword")
def map_feed_keyword(feed_id: int, body: FeedKeywordMapRequest) -> dict[str, Any]:
    """Quick-map an event summary or keyword to an effect on a feed and immediately re-match events."""
    with get_conn() as conn:
        feed_row = conn.execute("SELECT * FROM ics_feeds WHERE id = ?", (feed_id,)).fetchone()
        if not feed_row:
            raise HTTPException(status_code=404, detail="Feed not found")
        eff_row = conn.execute("SELECT id, name FROM effects WHERE id = ?", (body.effect_id,)).fetchone()
        if not eff_row:
            raise HTTPException(status_code=404, detail="Effect not found")

        keywords = json.loads(feed_row["auto_map_keywords_json"] or "{}")
        keywords[body.keyword.strip()] = body.effect_id
        conn.execute(
            "UPDATE ics_feeds SET auto_map_keywords_json = ? WHERE id = ?",
            (json.dumps(keywords), feed_id),
        )
        updated_row = conn.execute("SELECT * FROM ics_feeds WHERE id = ?", (feed_id,)).fetchone()

    total_events, matched_events = rematch_feed_events(feed_id)
    return {
        "feed": row_to_feed(updated_row),
        "total_events": total_events,
        "matched_events": matched_events,
    }


@router.delete("/{feed_id}")
def delete_feed(feed_id: int) -> dict[str, bool]:
    """Delete an ICS / Google Calendar feed and its cached events."""
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM ics_feeds WHERE id = ?", (feed_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Feed not found")
    refresh_daily_jobs()
    return {"deleted": True}


@router.post("/sync-all")
async def sync_all_feeds() -> dict[str, Any]:
    """Sync all enabled ICS and Google OAuth feeds now."""
    profile = get_controller_profile()
    with get_conn() as conn:
        feeds = [row_to_feed(r) for r in conn.execute("SELECT * FROM ics_feeds WHERE enabled = 1").fetchall()]
        effects = [row_to_effect(r) for r in conn.execute("SELECT * FROM effects").fetchall()]

    total_synced = 0
    total_matched = 0
    errors: list[dict[str, Any]] = []

    for feed in feeds:
        try:
            count, matched = await sync_single_feed(feed, profile, effects)
            total_synced += count
            total_matched += matched
        except Exception as exc:
            logger.exception("Failed syncing feed %s", feed["name"])
            errors.append({"feed_id": feed["id"], "name": feed["name"], "error": str(exc)})

    refresh_daily_jobs()
    return {
        "feeds_synced": len(feeds) - len(errors),
        "synced_events": total_synced,
        "matched_events": total_matched,
        "errors": errors,
    }


@router.post("/{feed_id}/sync")
async def sync_feed(feed_id: int) -> dict[str, Any]:
    """Fetch, parse, and match events from the configured ICS / Google Calendar feed."""
    profile = get_controller_profile()
    with get_conn() as conn:
        feed_row = conn.execute("SELECT * FROM ics_feeds WHERE id = ?", (feed_id,)).fetchone()
        if not feed_row:
            raise HTTPException(status_code=404, detail="Feed not found")
        feed = row_to_feed(feed_row)
        effects = [row_to_effect(r) for r in conn.execute("SELECT * FROM effects").fetchall()]

    try:
        count, matched = await sync_single_feed(feed, profile, effects)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid feed URL or response: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to sync feed: {exc}") from exc

    refresh_daily_jobs()
    return {"synced_events": count, "matched_events": matched}


@router.get("/{feed_id}/events")
def list_feed_events(feed_id: int) -> dict[str, Any]:
    """List cached events for a specific feed."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT ev.*, e.name AS matched_effect_name
            FROM calendar_events ev
            LEFT JOIN effects e ON e.id = ev.matched_effect_id
            WHERE ev.feed_id = ?
            ORDER BY ev.start_dt ASC
            LIMIT 200
            """,
            (feed_id,),
        ).fetchall()
    return {"events": [dict(r) for r in rows]}
