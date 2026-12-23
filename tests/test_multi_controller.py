"""Tests for multi-controller configuration, sync, apply, and scheduler broadcast."""

from __future__ import annotations

import json

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from backend.main import app
from backend.scheduler import execute_effect_job


def _mock_wled_device(mock: respx.MockRouter, host: str, name: str, led_count: int, segments: list[dict]) -> None:
    mock.get(f"http://{host}/json/info").mock(
        return_value=httpx.Response(
            200,
            json={
                "ver": "16.0.1",
                "name": name,
                "leds": {"count": led_count},
                "fxcount": 5,
                "palcount": 4,
            },
        )
    )
    mock.get(f"http://{host}/json/cfg").mock(
        return_value=httpx.Response(
            200,
            json={
                "hw": {"led": {"ins": segments}},
                "if": {"ntp": {"lt": 43.45, "ln": -112.03}},
            },
        )
    )
    mock.get(f"http://{host}/json/eff").mock(
        return_value=httpx.Response(200, json=["Solid", "Blink", "Breathe", "Rainbow", "Sparkle"])
    )
    mock.get(f"http://{host}/json/pal").mock(
        return_value=httpx.Response(200, json=["Default", "Party", "Sunset", "Forest"])
    )
    mock.get(f"http://{host}/json/fxdata").mock(return_value=httpx.Response(200, json=[]))
    mock.get(f"http://{host}/json/palx?page=0").mock(return_value=httpx.Response(200, json={"m": 0, "p": {}}))
    mock.get(f"http://{host}/json/state").mock(return_value=httpx.Response(200, json={"on": True, "bri": 255, "seg": []}))


def test_controller_crud_and_default_promotion() -> None:
    with TestClient(app) as client:
        # Initial default controller exists
        list_res = client.get("/api/controller/list")
        assert list_res.status_code == 200
        initial = list_res.json()["controllers"]
        assert len(initial) == 1
        first_id = initial[0]["id"]
        assert initial[0]["is_default"] is True

        # Cannot delete the last remaining controller
        del_last = client.delete(f"/api/controller/{first_id}")
        assert del_last.status_code == 400

        # Add second controller
        add_res = client.post(
            "/api/controller/list",
            json={"name": "Patio Strip", "host": "192.168.68.201", "enabled": True, "is_default": True},
        )
        assert add_res.status_code == 200
        second = add_res.json()["controller"]
        second_id = second["id"]
        assert second["is_default"] is True

        # Duplicate host rejected with 409
        dup_res = client.post(
            "/api/controller/list",
            json={"name": "Duplicate", "host": "192.168.68.201"},
        )
        assert dup_res.status_code == 409

        # Deleting default promotes remaining controller to default
        del_res = client.delete(f"/api/controller/{second_id}")
        assert del_res.status_code == 200
        after = client.get("/api/controller/list").json()["controllers"]
        assert len(after) == 1
        assert after[0]["id"] == first_id
        assert after[0]["is_default"] is True


def test_multi_controller_sync_and_apply() -> None:
    with TestClient(app) as client:
        c1_id = client.get("/api/controller/list").json()["controllers"][0]["id"]
        c2_res = client.post(
            "/api/controller/list",
            json={"name": "Garage", "host": "192.168.68.202", "enabled": True},
        )
        c2_id = c2_res.json()["controller"]["id"]

        with respx.mock(assert_all_called=False) as mock:
            _mock_wled_device(
                mock,
                "192.168.68.200",
                "House Eave",
                1078,
                [
                    {"start": 0, "len": 712, "pin": [16]},
                    {"start": 712, "len": 112, "pin": [3]},
                    {"start": 824, "len": 254, "pin": [1]},
                ],
            )
            _mock_wled_device(
                mock,
                "192.168.68.202",
                "Garage",
                300,
                [{"start": 0, "len": 300, "pin": [2]}],
            )

            sync_all_res = client.post("/api/controller/sync-all")
            assert sync_all_res.status_code == 200
            results = sync_all_res.json()["results"]
            assert len(results) == 2
            assert all(r["ok"] for r in results)

            state_route_1 = mock.post("http://192.168.68.200/json/state").mock(
                return_value=httpx.Response(200, json={"success": True})
            )
            state_route_2 = mock.post("http://192.168.68.202/json/state").mock(
                return_value=httpx.Response(200, json={"success": True})
            )

            apply_res = client.post(
                "/api/controller/apply",
                json={
                    "payload": {"on": True, "bri": 200, "seg": [{"fx": 3, "pal": 2}]},
                    "all_controllers": True,
                },
            )
            assert apply_res.status_code == 200
            assert apply_res.json()["ok"] is True
            assert len(apply_res.json()["results"]) == 2

            body1 = json.loads(state_route_1.calls[0].request.content.decode())
            body2 = json.loads(state_route_2.calls[0].request.content.decode())
            assert len(body1["seg"]) == 3
            assert body1["seg"][0]["stop"] == 712
            assert len(body2["seg"]) == 1
            assert body2["seg"][0]["stop"] == 300

            # Targeted apply to controller 2 only
            single_res = client.post(
                "/api/controller/apply",
                json={
                    "payload": {"on": True, "bri": 180, "seg": [{"fx": 1, "pal": 1}]},
                    "controller_ids": [c2_id],
                },
            )
            assert single_res.status_code == 200
            assert state_route_1.call_count == 1
            assert state_route_2.call_count == 2


@pytest.mark.asyncio
async def test_scheduler_broadcasts_to_enabled_and_supports_targeted_rule() -> None:
    with TestClient(app) as client:
        eff_res = client.post("/api/effects/import/curated", json={"slugs": ["warm-sunset"]})
        eff_id = eff_res.json()["imported"][0]["id"]

        c1_id = client.get("/api/controller/list").json()["controllers"][0]["id"]
        c2_id = client.post(
            "/api/controller/list",
            json={"name": "Patio", "host": "192.168.68.203", "enabled": True},
        ).json()["controller"]["id"]
        c3_id = client.post(
            "/api/controller/list",
            json={"name": "Disabled Yard", "host": "192.168.68.204", "enabled": False},
        ).json()["controller"]["id"]

        # Schedule rule validation for controller_id
        bad_rule = client.post(
            "/api/schedule/rules",
            json={
                "rule_type": "default",
                "effect_id": eff_id,
                "trigger_type": "sunset",
                "controller_id": 999999,
            },
        )
        assert bad_rule.status_code == 404

        good_rule = client.post(
            "/api/schedule/rules",
            json={
                "rule_type": "default",
                "effect_id": eff_id,
                "trigger_type": "sunset",
                "controller_id": c2_id,
            },
        )
        assert good_rule.status_code == 200
        assert good_rule.json()["rule"]["controller_id"] == c2_id

        with respx.mock(assert_all_called=False) as mock:
            r1 = mock.post("http://192.168.68.200/json/state").mock(return_value=httpx.Response(200, json={"success": True}))
            r2 = mock.post("http://192.168.68.203/json/state").mock(return_value=httpx.Response(200, json={"success": True}))
            r3 = mock.post("http://192.168.68.204/json/state").mock(return_value=httpx.Response(200, json={"success": True}))

            # Broadcast (controller_id=None) hits c1 and c2, skips disabled c3
            await execute_effect_job(eff_id, "schedule:default", "2026-12-23T17:30:00-07:00", controller_id=None)
            assert r1.call_count == 1
            assert r2.call_count == 1
            assert r3.call_count == 0

            # Targeted (controller_id=c2_id) hits only c2
            await execute_effect_job(eff_id, "schedule:date", "2026-12-23T18:00:00-07:00", controller_id=c2_id)
            assert r1.call_count == 1
            assert r2.call_count == 2
            assert r3.call_count == 0
