"""SQLite database initialization and repository helpers."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from backend.config import settings
from backend.models import ControllerProfile, SegmentSpec

DEFAULT_SEGMENTS = [
    SegmentSpec(id=0, start=0, stop=712, len=712, pin=16, name="Main Eave"),
    SegmentSpec(id=1, start=712, stop=824, len=112, pin=3, name="Section 2"),
    SegmentSpec(id=2, start=824, stop=1078, len=254, pin=1, name="Section 3"),
]

RULE_DEFAULT_PRIORITIES = {
    "date": 100,
    "holiday": 80,
    "date_range": 60,
    "day_of_week": 40,
    "default": 10,
}


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


def get_db_path() -> Path:
    """Return resolved database path, ensuring parent directory exists."""
    path = Path(settings.db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection with row_factory, WAL busy_timeout, and foreign keys enabled."""
    conn = sqlite3.connect(get_db_path(), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Create tables if they do not exist and seed default controller profile."""
    with get_conn() as conn:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS controller_profile (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                host TEXT NOT NULL,
                name TEXT NOT NULL,
                version TEXT NOT NULL,
                led_count INTEGER NOT NULL,
                fx_count INTEGER NOT NULL,
                pal_count INTEGER NOT NULL,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                timezone TEXT NOT NULL,
                segments_json TEXT NOT NULL,
                effects_json TEXT NOT NULL,
                fx_data_json TEXT NOT NULL DEFAULT '[]',
                palettes_json TEXT NOT NULL,
                palette_colors_json TEXT NOT NULL DEFAULT '{}',
                last_synced_at TEXT
            );

            CREATE TABLE IF NOT EXISTS controllers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                host TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL DEFAULT 'WLED',
                version TEXT NOT NULL DEFAULT 'unknown',
                led_count INTEGER NOT NULL DEFAULT 1078,
                fx_count INTEGER NOT NULL DEFAULT 220,
                pal_count INTEGER NOT NULL DEFAULT 74,
                latitude REAL NOT NULL DEFAULT 43.45,
                longitude REAL NOT NULL DEFAULT -112.03,
                timezone TEXT NOT NULL DEFAULT 'America/Boise',
                segments_json TEXT NOT NULL DEFAULT '[]',
                effects_json TEXT NOT NULL DEFAULT '[]',
                fx_data_json TEXT NOT NULL DEFAULT '[]',
                palettes_json TEXT NOT NULL DEFAULT '[]',
                palette_colors_json TEXT NOT NULL DEFAULT '{}',
                enabled INTEGER NOT NULL DEFAULT 1,
                is_default INTEGER NOT NULL DEFAULT 0,
                last_synced_at TEXT,
                created_at TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS effects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                source_type TEXT NOT NULL,
                source_url TEXT,
                payload_json TEXT NOT NULL,
                segment_mode TEXT NOT NULL DEFAULT 'mirror',
                tags_json TEXT NOT NULL DEFAULT '[]',
                preview_colors_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS schedule_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rule_type TEXT NOT NULL,
                start_date TEXT,
                end_date TEXT,
                days_of_week_json TEXT NOT NULL DEFAULT '[]',
                holiday_name TEXT,
                effect_id INTEGER NOT NULL REFERENCES effects(id) ON DELETE CASCADE,
                trigger_type TEXT NOT NULL DEFAULT 'sunset',
                trigger_time TEXT,
                offset_minutes INTEGER NOT NULL DEFAULT 0,
                brightness_override INTEGER,
                priority INTEGER NOT NULL DEFAULT 50,
                enabled INTEGER NOT NULL DEFAULT 1,
                google_event_id TEXT,
                google_calendar_id TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ics_feeds (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                feed_type TEXT NOT NULL DEFAULT 'google_calendar',
                url TEXT NOT NULL DEFAULT '',
                sync_interval_minutes INTEGER NOT NULL DEFAULT 30,
                auto_map_keywords_json TEXT NOT NULL DEFAULT '{}',
                match_titles_directly INTEGER NOT NULL DEFAULT 0,
                google_calendar_id TEXT,
                two_way_sync INTEGER NOT NULL DEFAULT 0,
                enabled INTEGER NOT NULL DEFAULT 1,
                last_synced_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS google_oauth_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                client_id TEXT NOT NULL DEFAULT '',
                client_secret TEXT NOT NULL DEFAULT '',
                redirect_uri TEXT NOT NULL DEFAULT '',
                access_token TEXT,
                refresh_token TEXT,
                token_expires_at TEXT,
                account_email TEXT,
                oauth_state TEXT,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS calendar_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                feed_id INTEGER NOT NULL REFERENCES ics_feeds(id) ON DELETE CASCADE,
                uid TEXT NOT NULL,
                summary TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                start_dt TEXT NOT NULL,
                end_dt TEXT NOT NULL,
                is_all_day INTEGER NOT NULL DEFAULT 0,
                matched_effect_id INTEGER REFERENCES effects(id) ON DELETE SET NULL,
                match_source TEXT
            );

            CREATE TABLE IF NOT EXISTS execution_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scheduled_for TEXT NOT NULL,
                executed_at TEXT NOT NULL,
                effect_id INTEGER,
                effect_name TEXT NOT NULL,
                trigger_source TEXT NOT NULL,
                status TEXT NOT NULL,
                error_message TEXT
            );
            """
        )

        # Migrate existing tables if columns are missing
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(controller_profile)").fetchall()}
        if "palette_colors_json" not in cols:
            conn.execute("ALTER TABLE controller_profile ADD COLUMN palette_colors_json TEXT NOT NULL DEFAULT '{}'")
        if "fx_data_json" not in cols:
            conn.execute("ALTER TABLE controller_profile ADD COLUMN fx_data_json TEXT NOT NULL DEFAULT '[]'")

        feed_cols = {r["name"] for r in conn.execute("PRAGMA table_info(ics_feeds)").fetchall()}
        if "match_titles_directly" not in feed_cols:
            conn.execute("ALTER TABLE ics_feeds ADD COLUMN match_titles_directly INTEGER NOT NULL DEFAULT 0")
        if "google_calendar_id" not in feed_cols:
            conn.execute("ALTER TABLE ics_feeds ADD COLUMN google_calendar_id TEXT")
        if "two_way_sync" not in feed_cols:
            conn.execute("ALTER TABLE ics_feeds ADD COLUMN two_way_sync INTEGER NOT NULL DEFAULT 0")

        rule_cols = {r["name"] for r in conn.execute("PRAGMA table_info(schedule_rules)").fetchall()}
        if "google_event_id" not in rule_cols:
            conn.execute("ALTER TABLE schedule_rules ADD COLUMN google_event_id TEXT")
        if "google_calendar_id" not in rule_cols:
            conn.execute("ALTER TABLE schedule_rules ADD COLUMN google_calendar_id TEXT")
        if "controller_id" not in rule_cols:
            conn.execute("ALTER TABLE schedule_rules ADD COLUMN controller_id INTEGER REFERENCES controllers(id) ON DELETE SET NULL")

        oauth_row = conn.execute("SELECT id FROM google_oauth_config WHERE id = 1").fetchone()
        if not oauth_row:
            conn.execute(
                """
                INSERT INTO google_oauth_config (id, client_id, client_secret, redirect_uri, updated_at)
                VALUES (1, ?, ?, ?, ?)
                """,
                (
                    settings.google_client_id,
                    settings.google_client_secret,
                    settings.google_redirect_uri,
                    utc_now_iso(),
                ),
            )

        row = conn.execute("SELECT id FROM controller_profile WHERE id = 1").fetchone()
        if not row:
            conn.execute(
                """
                INSERT INTO controller_profile (
                    id, host, name, version, led_count, fx_count, pal_count,
                    latitude, longitude, timezone, segments_json, effects_json,
                    palettes_json, last_synced_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    1,
                    settings.wled_host,
                    "WLED",
                    "16.0.1",
                    1078,
                    220,
                    74,
                    settings.default_lat,
                    settings.default_lon,
                    settings.timezone,
                    json.dumps([s.model_dump() for s in DEFAULT_SEGMENTS]),
                    "[]",
                    "[]",
                    None,
                ),
            )


        ctrl_count = conn.execute("SELECT COUNT(*) AS cnt FROM controllers").fetchone()["cnt"]
        if ctrl_count == 0:
            legacy = conn.execute("SELECT * FROM controller_profile WHERE id = 1").fetchone()
            if legacy:
                conn.execute(
                    """
                    INSERT INTO controllers (
                        id, host, name, version, led_count, fx_count, pal_count,
                        latitude, longitude, timezone, segments_json, effects_json,
                        fx_data_json, palettes_json, palette_colors_json,
                        enabled, is_default, last_synced_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, ?, ?)
                    """,
                    (
                        1,
                        legacy["host"],
                        legacy["name"],
                        legacy["version"],
                        legacy["led_count"],
                        legacy["fx_count"],
                        legacy["pal_count"],
                        legacy["latitude"],
                        legacy["longitude"],
                        legacy["timezone"],
                        legacy["segments_json"],
                        legacy["effects_json"],
                        legacy["fx_data_json"] or "[]",
                        legacy["palettes_json"],
                        legacy["palette_colors_json"] or "{}",
                        legacy["last_synced_at"],
                        utc_now_iso(),
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO controllers (
                        id, host, name, version, led_count, fx_count, pal_count,
                        latitude, longitude, timezone, segments_json, effects_json,
                        fx_data_json, palettes_json, palette_colors_json,
                        enabled, is_default, last_synced_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', '[]', '{}', 1, 1, ?, ?)
                    """,
                    (
                        1,
                        settings.wled_host,
                        "WLED",
                        "16.0.1",
                        1078,
                        220,
                        74,
                        settings.default_lat,
                        settings.default_lon,
                        settings.timezone,
                        json.dumps([s.model_dump() for s in DEFAULT_SEGMENTS]),
                        "[]",
                        None,
                        utc_now_iso(),
                    ),
                )


def _row_to_controller(row: sqlite3.Row) -> ControllerProfile:
    """Convert a controllers SQLite row to a ControllerProfile."""
    return ControllerProfile(
        id=row["id"],
        host=row["host"],
        name=row["name"],
        version=row["version"],
        led_count=row["led_count"],
        fx_count=row["fx_count"],
        pal_count=row["pal_count"],
        latitude=row["latitude"],
        longitude=row["longitude"],
        timezone=row["timezone"],
        segments=[SegmentSpec(**s) for s in json.loads(row["segments_json"] or "[]")],
        effects=json.loads(row["effects_json"] or "[]"),
        fx_data=json.loads(row["fx_data_json"] or "[]"),
        palettes=json.loads(row["palettes_json"] or "[]"),
        palette_colors=json.loads(row["palette_colors_json"] or "{}"),
        enabled=bool(row["enabled"]),
        is_default=bool(row["is_default"]),
        last_synced_at=row["last_synced_at"],
    )


def list_controllers(enabled_only: bool = False) -> list[ControllerProfile]:
    """Return all configured WLED controllers ordered by default first, then ID."""
    with get_conn() as conn:
        query = "SELECT * FROM controllers"
        if enabled_only:
            query += " WHERE enabled = 1"
        query += " ORDER BY is_default DESC, id ASC"
        rows = conn.execute(query).fetchall()
        if not rows and not enabled_only:
            init_db()
            rows = conn.execute("SELECT * FROM controllers ORDER BY is_default DESC, id ASC").fetchall()
        return [_row_to_controller(r) for r in rows]


def get_controller_profile(controller_id: int | None = None) -> ControllerProfile:
    """Load a specific controller by ID or the default controller profile from SQLite."""
    with get_conn() as conn:
        if controller_id is not None:
            row = conn.execute("SELECT * FROM controllers WHERE id = ?", (controller_id,)).fetchone()
            if not row:
                raise KeyError(f"Controller {controller_id} not found")
            return _row_to_controller(row)

        row = conn.execute("SELECT * FROM controllers ORDER BY is_default DESC, id ASC LIMIT 1").fetchone()
        if not row:
            init_db()
            row = conn.execute("SELECT * FROM controllers ORDER BY is_default DESC, id ASC LIMIT 1").fetchone()
        return _row_to_controller(row)


def create_controller(
    host: str,
    name: str = "WLED",
    enabled: bool = True,
    is_default: bool = False,
) -> ControllerProfile:
    """Insert a new WLED controller, inheriting location/timezone from the current default."""
    cleaned_host = host.strip()
    cleaned_name = name.strip() or "WLED"
    default_ctrl = get_controller_profile()
    with get_conn() as conn:
        if is_default:
            conn.execute("UPDATE controllers SET is_default = 0")
        cur = conn.execute(
            """
            INSERT INTO controllers (
                host, name, version, led_count, fx_count, pal_count,
                latitude, longitude, timezone, segments_json, effects_json,
                fx_data_json, palettes_json, palette_colors_json,
                enabled, is_default, last_synced_at, created_at
            ) VALUES (?, ?, 'unknown', 0, 220, 74, ?, ?, ?, '[]', '[]', '[]', '[]', '{}', ?, ?, NULL, ?)
            """,
            (
                cleaned_host,
                cleaned_name,
                default_ctrl.latitude,
                default_ctrl.longitude,
                default_ctrl.timezone,
                1 if enabled else 0,
                1 if is_default else 0,
                utc_now_iso(),
            ),
        )
        row = conn.execute("SELECT * FROM controllers WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _row_to_controller(row)


def save_controller_profile(profile: ControllerProfile) -> ControllerProfile:
    """Persist updated controller profile to SQLite."""
    with get_conn() as conn:
        if profile.is_default:
            conn.execute("UPDATE controllers SET is_default = 0 WHERE id != ?", (profile.id,))
        cur = conn.execute(
            """
            UPDATE controllers
            SET host = ?, name = ?, version = ?, led_count = ?, fx_count = ?, pal_count = ?,
                latitude = ?, longitude = ?, timezone = ?, segments_json = ?,
                effects_json = ?, fx_data_json = ?, palettes_json = ?, palette_colors_json = ?,
                enabled = ?, is_default = ?, last_synced_at = ?
            WHERE id = ?
            """,
            (
                profile.host,
                profile.name,
                profile.version,
                profile.led_count,
                profile.fx_count,
                profile.pal_count,
                profile.latitude,
                profile.longitude,
                profile.timezone,
                json.dumps([s.model_dump() for s in profile.segments]),
                json.dumps(profile.effects),
                json.dumps(profile.fx_data),
                json.dumps(profile.palettes),
                json.dumps(profile.palette_colors),
                1 if profile.enabled else 0,
                1 if profile.is_default else 0,
                profile.last_synced_at,
                profile.id,
            ),
        )
        if cur.rowcount == 0:
            raise KeyError(f"Controller {profile.id} not found")
    return profile


def delete_controller(controller_id: int) -> bool:
    """Delete a controller by ID, promoting another controller to default if needed."""
    with get_conn() as conn:
        total = conn.execute("SELECT COUNT(*) AS cnt FROM controllers").fetchone()["cnt"]
        row = conn.execute("SELECT id, is_default FROM controllers WHERE id = ?", (controller_id,)).fetchone()
        if not row:
            return False
        if total <= 1:
            raise ValueError("Cannot delete the only configured controller.")
        was_default = bool(row["is_default"])
        conn.execute("DELETE FROM controllers WHERE id = ?", (controller_id,))
        if was_default:
            next_row = conn.execute("SELECT id FROM controllers ORDER BY id ASC LIMIT 1").fetchone()
            if next_row:
                conn.execute("UPDATE controllers SET is_default = 1 WHERE id = ?", (next_row["id"],))
        return True


def log_execution(
    scheduled_for: str,
    effect_id: int | None,
    effect_name: str,
    trigger_source: str,
    status: str,
    error_message: str | None = None,
) -> None:
    """Insert an execution audit record."""
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO execution_logs (
                scheduled_for, executed_at, effect_id, effect_name,
                trigger_source, status, error_message
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                scheduled_for,
                utc_now_iso(),
                effect_id,
                effect_name,
                trigger_source,
                status,
                error_message,
            ),
        )


def row_to_effect(row: sqlite3.Row) -> dict[str, Any]:
    """Convert an effects SQLite row to a dictionary matching EffectRecord."""
    return {
        "id": row["id"],
        "name": row["name"],
        "source_type": row["source_type"],
        "source_url": row["source_url"],
        "payload": json.loads(row["payload_json"]),
        "segment_mode": row["segment_mode"],
        "tags": json.loads(row["tags_json"]),
        "preview_colors": json.loads(row["preview_colors_json"]),
        "created_at": row["created_at"],
    }


def row_to_rule(row: sqlite3.Row) -> dict[str, Any]:
    """Convert a schedule_rules SQLite row to a dictionary matching ScheduleRuleRecord."""
    keys = row.keys()
    return {
        "id": row["id"],
        "rule_type": row["rule_type"],
        "start_date": row["start_date"],
        "end_date": row["end_date"],
        "days_of_week": json.loads(row["days_of_week_json"]),
        "holiday_name": row["holiday_name"],
        "effect_id": row["effect_id"],
        "effect_name": row["effect_name"] if "effect_name" in keys else None,
        "trigger_type": row["trigger_type"],
        "trigger_time": row["trigger_time"],
        "offset_minutes": row["offset_minutes"],
        "brightness_override": row["brightness_override"],
        "priority": row["priority"],
        "enabled": bool(row["enabled"]),
        "google_event_id": row["google_event_id"] if "google_event_id" in keys else None,
        "google_calendar_id": row["google_calendar_id"] if "google_calendar_id" in keys else None,
        "controller_id": row["controller_id"] if "controller_id" in keys else None,
        "created_at": row["created_at"],
    }


def row_to_feed(row: sqlite3.Row) -> dict[str, Any]:
    """Convert an ics_feeds SQLite row to a dictionary matching FeedRecord."""
    keys = row.keys()
    return {
        "id": row["id"],
        "name": row["name"],
        "feed_type": row["feed_type"],
        "url": row["url"],
        "sync_interval_minutes": row["sync_interval_minutes"],
        "auto_map_keywords": json.loads(row["auto_map_keywords_json"] or "{}"),
        "match_titles_directly": bool(row["match_titles_directly"]) if "match_titles_directly" in keys else False,
        "google_calendar_id": row["google_calendar_id"] if "google_calendar_id" in keys else None,
        "two_way_sync": bool(row["two_way_sync"]) if "two_way_sync" in keys else False,
        "enabled": bool(row["enabled"]),
        "last_synced_at": row["last_synced_at"],
        "created_at": row["created_at"],
    }
