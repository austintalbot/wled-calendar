"""Calendar schedule rules, monthly resolution, and execution log endpoints."""

from __future__ import annotations

import calendar
import json
import logging
from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from backend.db import RULE_DEFAULT_PRIORITIES, get_conn, get_controller_profile, row_to_rule, utc_now_iso
from backend.google_calendar import (
    delete_google_calendar_event,
    get_two_way_target_calendar,
    push_date_rule_to_google_calendar,
)
from backend.models import ScheduleRuleCreate
from backend.scheduler import refresh_daily_jobs, resolve_day_schedule

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/schedule", tags=["schedule"])


@router.get("/month")
def get_month_schedule(
    year: int = Query(..., ge=2000, le=2100),
    month: int = Query(..., ge=1, le=12),
) -> dict[str, Any]:
    """Return day-by-day resolved effects, sunset times, and Google Calendar events for a month."""
    profile = get_controller_profile()
    _, num_days = calendar.monthrange(year, month)
    days = [resolve_day_schedule(date(year, month, day), profile).model_dump() for day in range(1, num_days + 1)]
    return {"year": year, "month": month, "days": days}


@router.get("/rules")
def list_rules() -> dict[str, Any]:
    """List all schedule rules ordered by priority."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT r.*, e.name AS effect_name
            FROM schedule_rules r
            JOIN effects e ON e.id = r.effect_id
            ORDER BY r.priority DESC, r.id DESC
            """
        ).fetchall()
    return {"rules": [row_to_rule(r) for r in rows]}


@router.post("/rules")
async def create_rule(body: ScheduleRuleCreate) -> dict[str, Any]:
    """Create a schedule rule (upserting existing default or same-date rules) and refresh today's jobs."""
    priority = body.priority if body.priority is not None else RULE_DEFAULT_PRIORITIES[body.rule_type]
    existing_google_event_id: str | None = None
    existing_google_cal_id: str | None = None

    with get_conn() as conn:
        eff = conn.execute("SELECT id, name FROM effects WHERE id = ?", (body.effect_id,)).fetchone()
        if not eff:
            raise HTTPException(status_code=404, detail="Target effect not found")
        if body.controller_id is not None:
            ctrl = conn.execute("SELECT id FROM controllers WHERE id = ?", (body.controller_id,)).fetchone()
            if not ctrl:
                raise HTTPException(status_code=404, detail="Target controller not found")

        existing_id: int | None = None
        if body.rule_type == "default":
            row = conn.execute("SELECT id FROM schedule_rules WHERE rule_type = 'default' ORDER BY id DESC LIMIT 1").fetchone()
            if row:
                existing_id = row["id"]
        elif body.rule_type == "date" and body.start_date:
            row = conn.execute(
                """
                SELECT id, google_event_id, google_calendar_id
                FROM schedule_rules
                WHERE rule_type = 'date' AND start_date = ?
                ORDER BY id DESC LIMIT 1
                """,
                (body.start_date,),
            ).fetchone()
            if row:
                existing_id = row["id"]
                existing_google_event_id = row["google_event_id"]
                existing_google_cal_id = row["google_calendar_id"]

        if existing_id is not None:
            conn.execute(
                """
                UPDATE schedule_rules
                SET rule_type = ?, start_date = ?, end_date = ?, days_of_week_json = ?,
                    holiday_name = ?, effect_id = ?, trigger_type = ?, trigger_time = ?,
                    offset_minutes = ?, brightness_override = ?, priority = ?, controller_id = ?, enabled = ?
                WHERE id = ?
                """,
                (
                    body.rule_type,
                    body.start_date,
                    body.end_date,
                    json.dumps(body.days_of_week),
                    body.holiday_name,
                    body.effect_id,
                    body.trigger_type,
                    body.trigger_time,
                    body.offset_minutes,
                    body.brightness_override,
                    priority,
                    body.controller_id,
                    1 if body.enabled else 0,
                    existing_id,
                ),
            )
            target_id = existing_id
        else:
            cur = conn.execute(
                """
                INSERT INTO schedule_rules (
                    rule_type, start_date, end_date, days_of_week_json, holiday_name,
                    effect_id, trigger_type, trigger_time, offset_minutes,
                    brightness_override, priority, controller_id, enabled, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    body.rule_type,
                    body.start_date,
                    body.end_date,
                    json.dumps(body.days_of_week),
                    body.holiday_name,
                    body.effect_id,
                    body.trigger_type,
                    body.trigger_time,
                    body.offset_minutes,
                    body.brightness_override,
                    priority,
                    body.controller_id,
                    1 if body.enabled else 0,
                    utc_now_iso(),
                ),
            )
            target_id = cur.lastrowid

        row = conn.execute(
            """
            SELECT r.*, e.name AS effect_name
            FROM schedule_rules r
            JOIN effects e ON e.id = r.effect_id
            WHERE r.id = ?
            """,
            (target_id,),
        ).fetchone()

    google_synced = False
    if body.rule_type == "date" and body.start_date and body.enabled:
        target_cal = get_two_way_target_calendar()
        if target_cal:
            profile = get_controller_profile()
            try:
                ev_id = await push_date_rule_to_google_calendar(
                    calendar_id=target_cal,
                    start_date=body.start_date,
                    effect_name=eff["name"],
                    trigger_type=body.trigger_type,
                    trigger_time=body.trigger_time,
                    tz_name=profile.timezone,
                    existing_event_id=existing_google_event_id if existing_google_cal_id == target_cal else None,
                )
                with get_conn() as conn:
                    conn.execute(
                        "UPDATE schedule_rules SET google_event_id = ?, google_calendar_id = ? WHERE id = ?",
                        (ev_id, target_cal, target_id),
                    )
                    row = conn.execute(
                        """
                        SELECT r.*, e.name AS effect_name
                        FROM schedule_rules r
                        JOIN effects e ON e.id = r.effect_id
                        WHERE r.id = ?
                        """,
                        (target_id,),
                    ).fetchone()
                google_synced = True
            except Exception as exc:
                logger.warning("Two-way Google Calendar push failed for rule %s: %s", target_id, exc)

    refresh_daily_jobs()
    return {"rule": row_to_rule(row), "google_synced": google_synced}


@router.put("/rules/{rule_id}")
async def update_rule(rule_id: int, body: ScheduleRuleCreate) -> dict[str, Any]:
    """Update an existing schedule rule and sync linked Google Calendar events."""
    priority = body.priority if body.priority is not None else RULE_DEFAULT_PRIORITIES[body.rule_type]
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT id, google_event_id, google_calendar_id FROM schedule_rules WHERE id = ?",
            (rule_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Rule not found")

        eff = conn.execute("SELECT id, name FROM effects WHERE id = ?", (body.effect_id,)).fetchone()
        if not eff:
            raise HTTPException(status_code=404, detail="Target effect not found")
        if body.controller_id is not None:
            ctrl = conn.execute("SELECT id FROM controllers WHERE id = ?", (body.controller_id,)).fetchone()
            if not ctrl:
                raise HTTPException(status_code=404, detail="Target controller not found")

        existing_google_event_id = existing["google_event_id"]
        existing_google_cal_id = existing["google_calendar_id"]

        conn.execute(
            """
            UPDATE schedule_rules
            SET rule_type = ?, start_date = ?, end_date = ?, days_of_week_json = ?,
                holiday_name = ?, effect_id = ?, trigger_type = ?, trigger_time = ?,
                offset_minutes = ?, brightness_override = ?, priority = ?, controller_id = ?, enabled = ?
            WHERE id = ?
            """,
            (
                body.rule_type,
                body.start_date,
                body.end_date,
                json.dumps(body.days_of_week),
                body.holiday_name,
                body.effect_id,
                body.trigger_type,
                body.trigger_time,
                body.offset_minutes,
                body.brightness_override,
                priority,
                body.controller_id,
                1 if body.enabled else 0,
                rule_id,
            ),
        )
        row = conn.execute(
            """
            SELECT r.*, e.name AS effect_name
            FROM schedule_rules r
            JOIN effects e ON e.id = r.effect_id
            WHERE r.id = ?
            """,
            (rule_id,),
        ).fetchone()

    google_synced = False
    if body.rule_type == "date" and body.start_date and body.enabled:
        target_cal = get_two_way_target_calendar()
        if target_cal:
            if existing_google_event_id and existing_google_cal_id and existing_google_cal_id != target_cal:
                try:
                    await delete_google_calendar_event(existing_google_cal_id, existing_google_event_id)
                except Exception as exc:
                    logger.warning("Failed deleting old Google Calendar event %s: %s", existing_google_event_id, exc)
            profile = get_controller_profile()
            try:
                ev_id = await push_date_rule_to_google_calendar(
                    calendar_id=target_cal,
                    start_date=body.start_date,
                    effect_name=eff["name"],
                    trigger_type=body.trigger_type,
                    trigger_time=body.trigger_time,
                    tz_name=profile.timezone,
                    existing_event_id=existing_google_event_id if existing_google_cal_id == target_cal else None,
                )
                with get_conn() as conn:
                    conn.execute(
                        "UPDATE schedule_rules SET google_event_id = ?, google_calendar_id = ? WHERE id = ?",
                        (ev_id, target_cal, rule_id),
                    )
                    row = conn.execute(
                        """
                        SELECT r.*, e.name AS effect_name
                        FROM schedule_rules r
                        JOIN effects e ON e.id = r.effect_id
                        WHERE r.id = ?
                        """,
                        (rule_id,),
                    ).fetchone()
                google_synced = True
            except Exception as exc:
                logger.warning("Two-way Google Calendar push failed for rule %s: %s", rule_id, exc)
    elif existing_google_event_id and existing_google_cal_id:
        try:
            await delete_google_calendar_event(existing_google_cal_id, existing_google_event_id)
        except Exception as exc:
            logger.warning("Failed deleting linked Google Calendar event %s: %s", existing_google_event_id, exc)
        with get_conn() as conn:
            conn.execute(
                "UPDATE schedule_rules SET google_event_id = NULL, google_calendar_id = NULL WHERE id = ?",
                (rule_id,),
            )
            row = conn.execute(
                """
                SELECT r.*, e.name AS effect_name
                FROM schedule_rules r
                JOIN effects e ON e.id = r.effect_id
                WHERE r.id = ?
                """,
                (rule_id,),
            ).fetchone()

    refresh_daily_jobs()
    return {"rule": row_to_rule(row), "google_synced": google_synced}


@router.delete("/rules/{rule_id}")
async def delete_rule(rule_id: int) -> dict[str, bool]:
    """Delete a schedule rule (and remove its linked Google Calendar event if two-way synced)."""
    google_event_id: str | None = None
    google_calendar_id: str | None = None
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT google_event_id, google_calendar_id FROM schedule_rules WHERE id = ?",
            (rule_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Rule not found")
        google_event_id = existing["google_event_id"]
        google_calendar_id = existing["google_calendar_id"]
        conn.execute("DELETE FROM schedule_rules WHERE id = ?", (rule_id,))

    if google_event_id and google_calendar_id:
        try:
            await delete_google_calendar_event(google_calendar_id, google_event_id)
        except Exception as exc:
            logger.warning("Failed deleting linked Google Calendar event %s: %s", google_event_id, exc)

    refresh_daily_jobs()
    return {"deleted": True}


@router.get("/logs")
def list_logs(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    """Return recent scheduler and manual execution logs."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM execution_logs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return {"logs": [dict(r) for r in rows]}
