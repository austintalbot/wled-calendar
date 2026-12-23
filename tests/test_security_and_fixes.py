"""Tests for security hardening and bug fixes in wled-calendar."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient

import backend.main as main_mod
import backend.routers.schedule as schedule_router
import backend.scheduler as scheduler_mod
from backend.config import settings
from backend.db import get_controller_profile, save_controller_profile
from backend.importers.safe_http import safe_fetch_text, validate_external_url
from backend.scheduler import replace_feed_events, resolve_day_schedule


def test_spa_path_traversal_blocked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if not main_mod.FRONTEND_DIST.exists():
        pytest.skip("frontend/dist not present in workspace")

    secret_file = tmp_path / "secret.db"
    secret_file.write_text("SECRET_DB_CONTENT")

    with TestClient(main_mod.app) as client:
        res = client.get("/..%2F..%2F..%2Fetc%2Fpasswd")
        assert res.status_code == 200
        assert "root:" not in res.text
        assert "<!doctype html" in res.text.lower() or "<html" in res.text.lower()


def test_ssrf_validation_blocks_local_and_private_targets(monkeypatch: pytest.MonkeyPatch) -> None:
    for bad_url in [
        "file:///etc/passwd",
        "http://127.0.0.1:8000/api/health",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/presets.json",
        "http://192.168.1.10/presets.json",
        "http://localhost/presets.json",
        "http://wled.local/presets.json",
    ]:
        with pytest.raises(ValueError):
            validate_external_url(bad_url)

    monkeypatch.setattr(
        "backend.importers.safe_http.socket.getaddrinfo",
        lambda host, port, type=0: [(2, 1, 6, "", ("127.0.0.1", port))],
    )
    with pytest.raises(ValueError, match="disallowed IP"):
        validate_external_url("https://rebind.example.com/presets.json")

    with TestClient(main_mod.app) as client:
        res = client.post(
            "/api/feeds",
            json={
                "name": "Local SSRF",
                "feed_type": "holiday_ics",
                "url": "http://127.0.0.1:8080/internal.ics",
            },
        )
        assert res.status_code == 422


@pytest.mark.asyncio
async def test_safe_fetch_text_enforces_size_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "backend.importers.safe_http.socket.getaddrinfo",
        lambda host, port, type=0: [(2, 1, 6, "", ("93.184.216.34", port))],
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"A" * 2048)

    transport = httpx.MockTransport(handler)
    orig_async_client = httpx.AsyncClient

    def mocked_client(*args, **kwargs):
        kwargs["transport"] = transport
        return orig_async_client(*args, **kwargs)

    monkeypatch.setattr("backend.importers.safe_http.httpx.AsyncClient", mocked_client)

    with pytest.raises(ValueError, match="maximum allowed size"):
        await safe_fetch_text("https://example.com/huge.json", max_bytes=512)


def test_invalid_timezone_rejected_and_startup_falls_back() -> None:
    with TestClient(main_mod.app) as client:
        bad_res = client.put("/api/controller/settings", json={"timezone": "Not/A_Zone"})
        assert bad_res.status_code == 422
        assert get_controller_profile().timezone == "America/Boise"

        bad_coords = client.put("/api/controller/settings", json={"latitude": 120.0})
        assert bad_coords.status_code == 422

    # Simulate corrupt timezone persisted in DB and verify app lifespan startup + resolution still works
    profile = get_controller_profile()
    profile.timezone = "Invalid/Corrupt_Zone"
    save_controller_profile(profile)

    with TestClient(main_mod.app) as client:
        assert client.get("/api/health").status_code == 200
        summary = resolve_day_schedule(datetime.now(ZoneInfo("America/Boise")).date())
        assert summary.sunset_time is not None


def test_cors_restriction_and_optional_api_token(monkeypatch: pytest.MonkeyPatch) -> None:
    with TestClient(main_mod.app) as client:
        # Disallowed origin should not receive Access-Control-Allow-Origin
        evil = client.options(
            "/api/feeds",
            headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
        )
        assert "access-control-allow-origin" not in {k.lower(): v for k, v in evil.headers.items()}

        local = client.options(
            "/api/feeds",
            headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"},
        )
        assert local.headers.get("access-control-allow-origin") == "http://localhost:5173"

        monkeypatch.setattr(settings, "api_token", "super-secret-token")
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/feeds").status_code == 401
        assert client.get("/api/feeds", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.get("/api/feeds", headers={"Authorization": "Bearer super-secret-token"}).status_code == 200


def test_overnight_and_sunset_spanning_timed_events(monkeypatch: pytest.MonkeyPatch) -> None:
    tz = ZoneInfo("America/Boise")
    fake_now = datetime(2026, 12, 23, 0, 10, tzinfo=tz)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return fake_now if tz is None else fake_now.astimezone(tz)

    monkeypatch.setattr(scheduler_mod, "datetime", FixedDateTime)

    with TestClient(main_mod.app) as client:
        res = client.post(
            "/api/effects/import/curated",
            json={"slugs": ["warm-sunset", "christmas-twinkle"]},
        )
        effects = res.json()["imported"]
        base_id = effects[0]["id"]
        event_id = effects[1]["id"]

        # Default rule at fixed 18:00
        client.post(
            "/api/schedule/rules",
            json={
                "rule_type": "default",
                "effect_id": base_id,
                "trigger_type": "fixed_time",
                "trigger_time": "18:00",
            },
        )
        feed_res = client.post(
            "/api/feeds",
            json={
                "name": "Test Cal",
                "feed_type": "google_calendar",
                "url": "https://calendar.google.com/calendar/ical/test/basic.ics",
            },
        )
        feed_id = feed_res.json()["feed"]["id"]

        # 1) Overnight event ending at 02:00 today (before 18:00 baseline)
        # 2) Timed event spanning 17:30-19:00 today (covering 18:00 baseline)
        replace_feed_events(
            feed_id,
            [
                {
                    "uid": "overnight-1",
                    "summary": "Late Party",
                    "description": "",
                    "start_dt": "2026-12-22T22:00:00-07:00",
                    "end_dt": "2026-12-23T02:00:00-07:00",
                    "is_all_day": False,
                    "matched_effect_id": event_id,
                    "match_source": "title:Christmas",
                },
                {
                    "uid": "spanning-1",
                    "summary": "Dinner",
                    "description": "",
                    "start_dt": "2026-12-23T17:30:00-07:00",
                    "end_dt": "2026-12-23T19:00:00-07:00",
                    "is_all_day": False,
                    "matched_effect_id": event_id,
                    "match_source": "title:Christmas",
                },
            ],
        )

        scheduler_mod.refresh_daily_jobs()
        job_ids = {j.id for j in scheduler_mod._scheduler.get_jobs()}  # type: ignore[union-attr]

        # Overnight event MUST schedule gcal_end even though 02:00 < 18:00 baseline
        assert any(jid.startswith("gcal_end_") for jid in job_ids)
        # Baseline at 18:00 MUST be skipped because spanning-1 covers 17:30..19:00
        assert "daily_baseline_2026-12-23" not in job_ids


def test_update_rule_validates_effect_and_syncs_google(monkeypatch: pytest.MonkeyPatch) -> None:
    push_mock = AsyncMock(return_value="gcal-evt-123")
    delete_mock = AsyncMock(return_value=None)
    monkeypatch.setattr(schedule_router, "get_two_way_target_calendar", lambda: "primary")
    monkeypatch.setattr(schedule_router, "push_date_rule_to_google_calendar", push_mock)
    monkeypatch.setattr(schedule_router, "delete_google_calendar_event", delete_mock)

    with TestClient(main_mod.app) as client:
        eff_res = client.post(
            "/api/effects/import/curated",
            json={"slugs": ["warm-sunset", "christmas-twinkle"]},
        )
        eff1 = eff_res.json()["imported"][0]["id"]
        eff2 = eff_res.json()["imported"][1]["id"]

        create_res = client.post(
            "/api/schedule/rules",
            json={
                "rule_type": "date",
                "start_date": "2026-12-25",
                "effect_id": eff1,
                "trigger_type": "sunset",
                "enabled": True,
            },
        )
        assert create_res.status_code == 200
        rule_id = create_res.json()["rule"]["id"]
        assert push_mock.await_count == 1

        # Missing effect_id -> 404 (not 500 IntegrityError)
        bad_put = client.put(
            f"/api/schedule/rules/{rule_id}",
            json={
                "rule_type": "date",
                "start_date": "2026-12-25",
                "effect_id": 999999,
                "trigger_type": "sunset",
                "enabled": True,
            },
        )
        assert bad_put.status_code == 404

        # Valid update -> pushes update to Google Calendar
        ok_put = client.put(
            f"/api/schedule/rules/{rule_id}",
            json={
                "rule_type": "date",
                "start_date": "2026-12-25",
                "effect_id": eff2,
                "trigger_type": "fixed_time",
                "trigger_time": "19:00",
                "enabled": True,
            },
        )
        assert ok_put.status_code == 200
        assert ok_put.json()["google_synced"] is True
        assert push_mock.await_count == 2

        # Disabling date rule -> deletes linked Google Calendar event
        disable_put = client.put(
            f"/api/schedule/rules/{rule_id}",
            json={
                "rule_type": "date",
                "start_date": "2026-12-25",
                "effect_id": eff2,
                "trigger_type": "fixed_time",
                "trigger_time": "19:00",
                "enabled": False,
            },
        )
        assert disable_put.status_code == 200
        assert disable_put.json()["google_synced"] is False
        assert delete_mock.await_count == 1
