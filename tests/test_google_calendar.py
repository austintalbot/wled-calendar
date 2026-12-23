"""Tests for enhanced ICS matching, keyword mapping, Google OAuth 2.0, and two-way sync."""

from __future__ import annotations

from datetime import date, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import respx
from fastapi.testclient import TestClient

from backend.config import settings
from backend.db import init_db
from backend.importers.ics_importer import match_event_to_effect
from backend.main import app


def _setup_temp_db(tmp_path) -> None:
    settings.db_path = str(tmp_path / "test_gcal.db")
    init_db()


def test_direct_title_matching_exact_substring_and_fuzzy():
    effects = [
        {"id": 1, "name": "Christmas Twinkle", "tags": ["holiday"]},
        {"id": 2, "name": "Warm White Eaves", "tags": ["everyday"]},
        {"id": 3, "name": "Ocean Breeze", "tags": ["summer"]},
    ]

    # Disabled by default: plain title does not match non-holiday effect
    eff_id, source = match_event_to_effect("Ocean Breeze", "", effects, match_titles_directly=False)
    assert eff_id is None
    assert source is None

    # Exact match when enabled
    eff_id, source = match_event_to_effect("Ocean Breeze", "", effects, match_titles_directly=True)
    assert eff_id == 3
    assert source == "title:Ocean Breeze"

    # Substring match when enabled (both summary-in-effect and effect-in-summary)
    eff_id, source = match_event_to_effect("Warm White", "", effects, match_titles_directly=True)
    assert eff_id == 2
    eff_id, source = match_event_to_effect("Tonight: Ocean Breeze", "", effects, match_titles_directly=True)
    assert eff_id == 3

    # Fuzzy match for minor typos
    eff_id, source = match_event_to_effect("Ocen Breze", "", effects, match_titles_directly=True)
    assert eff_id == 3
    assert source == "title_fuzzy:Ocean Breeze"


def test_feed_keyword_mapping_and_rematch(tmp_path):
    _setup_temp_db(tmp_path)
    today = date.today()
    tomorrow = today + timedelta(days=1)
    ics_body = "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Test//Test//EN",
            "BEGIN:VEVENT",
            "UID:date-night-1",
            f"DTSTART;VALUE=DATE:{today.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{tomorrow.strftime('%Y%m%d')}",
            "SUMMARY:Date Night Dinner",
            "END:VEVENT",
            "END:VCALENDAR",
        ]
    )

    with respx.mock(assert_all_called=False) as mock_http:
        mock_http.get("https://example.com/family.ics").mock(return_value=httpx.Response(200, text=ics_body))

        with TestClient(app) as client:
            eff_resp = client.post(
                "/api/effects",
                json={"name": "Romantic Glow", "payload": {"on": True, "seg": [{"fx": 0}]}},
            )
            assert eff_resp.status_code == 200
            eff_id = eff_resp.json()["effect"]["id"]

            feed_resp = client.post(
                "/api/feeds",
                json={
                    "name": "Family Cal",
                    "feed_type": "google_calendar",
                    "url": "https://example.com/family.ics",
                    "match_titles_directly": False,
                },
            )
            assert feed_resp.status_code == 200
            feed_id = feed_resp.json()["feed"]["id"]

            sync_resp = client.post(f"/api/feeds/{feed_id}/sync")
            assert sync_resp.status_code == 200
            assert sync_resp.json()["synced_events"] == 1
            assert sync_resp.json()["matched_events"] == 0

            # Map keyword "Date Night" -> Romantic Glow and verify immediate re-match
            map_resp = client.post(
                f"/api/feeds/{feed_id}/map-keyword",
                json={"keyword": "Date Night", "effect_id": eff_id},
            )
            assert map_resp.status_code == 200
            assert map_resp.json()["matched_events"] == 1

            events_resp = client.get(f"/api/feeds/{feed_id}/events")
            assert events_resp.json()["events"][0]["matched_effect_id"] == eff_id


def test_google_oauth_connect_sync_and_two_way_push(tmp_path):
    _setup_temp_db(tmp_path)
    today_iso = date.today().isoformat()
    tomorrow_iso = (date.today() + timedelta(days=1)).isoformat()

    with respx.mock(assert_all_called=False) as mock_http:
        mock_http.post("https://oauth2.googleapis.com/token").mock(
            return_value=httpx.Response(
                200,
                json={
                    "access_token": "ya29.test-access-token",
                    "refresh_token": "1//test-refresh-token",
                    "expires_in": 3600,
                },
            )
        )
        mock_http.get("https://www.googleapis.com/calendar/v3/users/me/calendarList/primary").mock(
            return_value=httpx.Response(200, json={"id": "lights@example.com", "summary": "lights@example.com"})
        )
        mock_http.post("https://www.googleapis.com/calendar/v3/calendars").mock(
            return_value=httpx.Response(200, json={"id": "wled-cal-123@group.calendar.google.com", "summary": "WLED Lights"})
        )
        mock_http.get(
            "https://www.googleapis.com/calendar/v3/calendars/wled-cal-123%40group.calendar.google.com/events"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "gcal-ev-1",
                            "summary": "Aurora Borealis",
                            "start": {"date": today_iso},
                            "end": {"date": tomorrow_iso},
                        }
                    ]
                },
            )
        )
        push_route = mock_http.post(
            "https://www.googleapis.com/calendar/v3/calendars/wled-cal-123%40group.calendar.google.com/events"
        ).mock(return_value=httpx.Response(200, json={"id": "pushed-ev-99"}))
        delete_route = mock_http.delete(
            "https://www.googleapis.com/calendar/v3/calendars/wled-cal-123%40group.calendar.google.com/events/pushed-ev-99"
        ).mock(return_value=httpx.Response(204))

        with TestClient(app) as client:
            # 1. Configure OAuth client credentials
            cfg_resp = client.put(
                "/api/google/config",
                json={"client_id": "test-client-id", "client_secret": "test-client-secret"},
            )
            assert cfg_resp.status_code == 200
            assert cfg_resp.json()["configured"] is True

            # 2. Generate auth URL and simulate Google callback
            auth_resp = client.get("/api/google/auth-url")
            assert auth_resp.status_code == 200
            parsed = urlparse(auth_resp.json()["url"])
            state = parse_qs(parsed.query)["state"][0]

            cb_resp = client.get(f"/api/google/callback?code=auth-code-123&state={state}", follow_redirects=False)
            assert cb_resp.status_code in (302, 307)
            assert "google_auth=success" in cb_resp.headers["location"]

            status_resp = client.get("/api/google/status")
            assert status_resp.json()["connected"] is True
            assert status_resp.json()["account_email"] == "lights@example.com"

            # 3. Create effect and dedicated 'WLED Lights' calendar (with direct title match + 2-way sync)
            eff_resp = client.post(
                "/api/effects",
                json={"name": "Aurora Borealis", "payload": {"on": True, "seg": [{"fx": 38}]}},
            )
            eff_id = eff_resp.json()["effect"]["id"]

            create_cal_resp = client.post("/api/google/calendars/create-wled")
            assert create_cal_resp.status_code == 200
            assert create_cal_resp.json()["feed"]["two_way_sync"] is True
            assert create_cal_resp.json()["synced_events"] == 1
            assert create_cal_resp.json()["matched_events"] == 1

            # 4. Create a date override rule -> should push to Google Calendar
            rule_resp = client.post(
                "/api/schedule/rules",
                json={
                    "rule_type": "date",
                    "start_date": tomorrow_iso,
                    "effect_id": eff_id,
                    "trigger_type": "sunset",
                },
            )
            assert rule_resp.status_code == 200
            assert rule_resp.json()["google_synced"] is True
            rule_id = rule_resp.json()["rule"]["id"]
            assert rule_resp.json()["rule"]["google_event_id"] == "pushed-ev-99"
            assert push_route.called

            # 5. Delete rule -> should delete linked Google Calendar event
            del_resp = client.delete(f"/api/schedule/rules/{rule_id}")
            assert del_resp.status_code == 200
            assert delete_route.called
