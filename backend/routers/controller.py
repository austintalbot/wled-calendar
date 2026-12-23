"""WLED controller status, sync, and live apply endpoints."""

from __future__ import annotations

import asyncio
import sqlite3
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
import websockets

from backend.db import (
    create_controller,
    delete_controller,
    get_conn,
    get_controller_profile,
    list_controllers,
    log_execution,
    row_to_effect,
    save_controller_profile,
    utc_now_iso,
)
from backend.models import ControllerCreate, ControllerSettingsUpdate, SegmentMode
from backend.scheduler import reconfigure_scheduler
from backend.wled_client import (
    adapt_payload_to_controller,
    apply_payload_to_controllers,
    apply_state,
    delete_preset_from_controller,
    fetch_controller_presets,
    fetch_live_state,
    save_preset_to_controller,
    sync_all_controllers,
    sync_controller_profile,
)

router = APIRouter(prefix="/api/controller", tags=["controller"])


class ApplyRequest(BaseModel):
    """Apply either a saved effect_id or a raw WLED payload immediately."""

    effect_id: int | None = None
    payload: dict[str, Any] | None = None
    segment_mode: SegmentMode = "mirror"
    brightness_override: int | None = None
    controller_id: int | None = None
    controller_ids: list[int] | None = None
    all_controllers: bool = False


class SavePresetRequest(BaseModel):
    """Save or overwrite a preset slot on the WLED controller."""

    effect_id: int
    slot_id: int = Field(..., ge=1, le=250)
    name: str | None = None
    controller_id: int | None = None


def _get_profile_or_404(controller_id: int | None = None):
    try:
        return get_controller_profile(controller_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Controller {controller_id} not found") from exc


@router.get("/list")
async def list_all_controllers(include_live: bool = Query(default=False)) -> dict[str, Any]:
    """List all configured WLED controllers, optionally checking live status."""
    controllers = list_controllers()
    if not include_live:
        return {"controllers": [c.model_dump() for c in controllers]}

    async def _probe(c):
        try:
            live = await fetch_live_state(c.host, controller_id=c.id)
            return {"profile": c.model_dump(), "online": True, "error": None, "live_state": live["state"]}
        except Exception as exc:
            return {"profile": c.model_dump(), "online": False, "error": str(exc), "live_state": None}

    items = list(await asyncio.gather(*(_probe(c) for c in controllers)))
    return {"controllers": items}


@router.post("/list")
async def add_controller(body: ControllerCreate) -> dict[str, Any]:
    """Register a new WLED controller and attempt an initial hardware sync."""
    try:
        created = create_controller(
            host=body.host,
            name=body.name,
            enabled=body.enabled,
            is_default=body.is_default,
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=409, detail=f"Controller host {body.host.strip()!r} already exists") from exc

    synced = False
    try:
        created = await sync_controller_profile(host=created.host, controller_id=created.id)
        synced = True
    except Exception:
        pass
    return {"controller": created.model_dump(), "synced": synced}


@router.post("/sync-all")
async def sync_all() -> dict[str, Any]:
    """Sync hardware profiles for all enabled controllers."""
    results = await sync_all_controllers()
    return {"results": results}


@router.get("/status")
async def get_status(controller_id: int | None = Query(default=None)) -> dict[str, Any]:
    """Return cached controller profile plus live WLED state if reachable."""
    profile = _get_profile_or_404(controller_id)
    online = False
    live_state: dict[str, Any] | None = None
    live_info: dict[str, Any] | None = None
    error: str | None = None

    try:
        live = await fetch_live_state(profile.host, controller_id=profile.id)
        online = True
        live_state = live["state"]
        live_info = live["info"]
    except Exception as exc:
        error = str(exc)

    return {
        "online": online,
        "error": error,
        "profile": profile.model_dump(),
        "controllers": [c.model_dump() for c in list_controllers()],
        "live_state": live_state,
        "live_info": live_info,
    }


@router.post("/sync")
async def sync_profile(controller_id: int | None = Query(default=None)) -> dict[str, Any]:
    """Sync hardware segments, effects, palettes, and coordinates from WLED."""
    profile = _get_profile_or_404(controller_id)
    try:
        updated = await sync_controller_profile(profile.host, controller_id=profile.id)
        return {"profile": updated.model_dump()}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to sync WLED at {profile.host}: {exc}") from exc


@router.post("/{controller_id}/sync")
async def sync_controller_by_id(controller_id: int) -> dict[str, Any]:
    """Sync a specific controller by ID."""
    profile = _get_profile_or_404(controller_id)
    try:
        updated = await sync_controller_profile(profile.host, controller_id=profile.id)
        return {"profile": updated.model_dump()}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to sync WLED at {profile.host}: {exc}") from exc


@router.get("/presets")
async def get_controller_presets(controller_id: int | None = Query(default=None)) -> dict[str, Any]:
    """Fetch saved presets directly from the WLED controller /presets.json."""
    profile = _get_profile_or_404(controller_id)
    try:
        presets = await fetch_controller_presets(profile.host, controller_id=profile.id)
        return {"presets": presets}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch presets from {profile.host}: {exc}") from exc


def _apply_settings_update(profile, body: ControllerSettingsUpdate):
    if body.timezone is not None:
        tz_name = body.timezone.strip()
        try:
            ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
            raise HTTPException(status_code=422, detail=f"Invalid IANA timezone: {tz_name!r}") from exc
        profile.timezone = tz_name
    if body.host is not None:
        profile.host = body.host.strip()
    if body.name is not None:
        cleaned_name = body.name.strip()
        if cleaned_name:
            profile.name = cleaned_name
    if body.latitude is not None:
        profile.latitude = body.latitude
    if body.longitude is not None:
        profile.longitude = body.longitude
    if body.enabled is not None:
        profile.enabled = body.enabled
    if body.is_default is not None:
        profile.is_default = body.is_default
    try:
        saved = save_controller_profile(profile)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=409, detail=f"Controller host {profile.host!r} already exists") from exc
    reconfigure_scheduler()
    return saved


@router.put("/settings")
async def update_controller_settings(
    body: ControllerSettingsUpdate,
    controller_id: int | None = Query(default=None),
) -> dict[str, Any]:
    """Update controller host, coordinates, or timezone."""
    profile = _get_profile_or_404(controller_id)
    saved = _apply_settings_update(profile, body)
    return {"profile": saved.model_dump()}


@router.put("/{controller_id}")
async def update_controller_by_id(controller_id: int, body: ControllerSettingsUpdate) -> dict[str, Any]:
    """Update a specific controller by ID."""
    profile = _get_profile_or_404(controller_id)
    saved = _apply_settings_update(profile, body)
    return {"profile": saved.model_dump()}


@router.delete("/{controller_id}")
async def remove_controller(controller_id: int) -> dict[str, bool]:
    """Delete a controller by ID (refuses to delete the last remaining controller)."""
    try:
        deleted = delete_controller(controller_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Controller {controller_id} not found")
    return {"deleted": True}


@router.post("/presets/save")
async def save_controller_preset(body: SavePresetRequest) -> dict[str, Any]:
    """Save or overwrite a saved effect into a WLED controller preset slot (1-250)."""
    profile = _get_profile_or_404(body.controller_id)
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM effects WHERE id = ?", (body.effect_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Effect not found")

    effect = row_to_effect(row)
    preset_name = (body.name or effect["name"]).strip()[:32]
    payload = adapt_payload_to_controller(effect["payload"], profile, segment_mode=effect["segment_mode"])

    try:
        res = await save_preset_to_controller(body.slot_id, preset_name, payload, host=profile.host)
        log_execution(utc_now_iso(), body.effect_id, preset_name, f"preset_save:{profile.name}:#{body.slot_id}", "success")
        return {"ok": True, "slot_id": body.slot_id, "name": preset_name, "wled_response": res}
    except Exception as exc:
        log_execution(utc_now_iso(), body.effect_id, preset_name, f"preset_save:{profile.name}:#{body.slot_id}", "error", str(exc))
        raise HTTPException(status_code=502, detail=f"Failed to save preset to WLED: {exc}") from exc


@router.delete("/presets/{slot_id}")
async def remove_controller_preset(
    slot_id: int,
    controller_id: int | None = Query(default=None),
) -> dict[str, Any]:
    """Delete a preset slot (1-250) from the WLED controller."""
    profile = _get_profile_or_404(controller_id)
    try:
        res = await delete_preset_from_controller(slot_id, host=profile.host)
        return {"ok": True, "deleted_slot": slot_id, "wled_response": res}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to delete preset from WLED: {exc}") from exc


@router.post("/apply")
async def apply_now(body: ApplyRequest) -> dict[str, Any]:
    """Immediately push an effect or raw WLED state to one or more controllers."""
    effect_name = "Custom State"
    effect_id = body.effect_id
    raw_payload: dict[str, Any]
    seg_mode = body.segment_mode

    if effect_id is not None:
        with get_conn() as conn:
            row = conn.execute("SELECT * FROM effects WHERE id = ?", (effect_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Effect not found")
        effect = row_to_effect(row)
        effect_name = effect["name"]
        raw_payload = effect["payload"]
        seg_mode = effect["segment_mode"]
    elif body.payload is not None:
        raw_payload = body.payload
    else:
        raise HTTPException(status_code=400, detail="Provide either effect_id or payload")

    if body.all_controllers or body.controller_ids:
        target_ids = None if body.all_controllers else body.controller_ids
        if target_ids:
            for cid in target_ids:
                _get_profile_or_404(cid)
        results = await apply_payload_to_controllers(
            raw_payload,
            segment_mode=seg_mode,
            brightness_override=body.brightness_override,
            controller_ids=target_ids,
        )
        for item in results:
            log_execution(
                utc_now_iso(),
                effect_id,
                effect_name,
                f"manual:{item['name']}",
                "success" if item["ok"] else "error",
                item["error"],
            )
        any_ok = any(r["ok"] for r in results)
        if not any_ok:
            raise HTTPException(
                status_code=502,
                detail=f"Failed to apply to WLED controllers: {results[0]['error'] if results else 'no targets'}",
            )
        first = results[0]
        return {
            "ok": all(r["ok"] for r in results),
            "results": results,
            "applied_payload": first["applied_payload"],
            "wled_response": first["wled_response"],
        }

    profile = _get_profile_or_404(body.controller_id)
    payload = adapt_payload_to_controller(
        raw_payload,
        profile,
        segment_mode=seg_mode,
        brightness_override=body.brightness_override,
    )

    try:
        result = await apply_state(payload, host=profile.host)
        log_execution(utc_now_iso(), effect_id, effect_name, f"manual:{profile.name}", "success")
        return {"ok": True, "applied_payload": payload, "wled_response": result}
    except Exception as exc:
        log_execution(utc_now_iso(), effect_id, effect_name, f"manual:{profile.name}", "error", str(exc))
        raise HTTPException(status_code=502, detail=f"Failed to apply to WLED: {exc}") from exc


@router.websocket("/live-stream")
async def live_stream(websocket: WebSocket, controller_id: int | None = Query(default=None)) -> None:
    """Proxy WLED's WebSocket live-view RGB stream (`lv: true`) to the browser."""
    await websocket.accept()
    try:
        profile = get_controller_profile(controller_id)
    except KeyError:
        await websocket.close(code=1008)
        return
    wled_ws_url = f"ws://{profile.host}/ws"

    try:
        async with websockets.connect(wled_ws_url, proxy=None, open_timeout=5) as wled_ws:
            await wled_ws.send('{"lv":true}')

            async def forward_from_wled() -> None:
                async for msg in wled_ws:
                    if isinstance(msg, (bytes, bytearray)) and len(msg) > 2 and msg[0] == 0x4C:
                        await websocket.send_bytes(bytes(msg))

            async def watch_client() -> None:
                while True:
                    await websocket.receive_text()

            t1 = asyncio.create_task(forward_from_wled())
            t2 = asyncio.create_task(watch_client())
            _, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            try:
                await wled_ws.send('{"lv":false}')
            except Exception:
                pass
    except (WebSocketDisconnect, Exception):
        pass
    finally:
        try:
            await websocket.close()
        except Exception:
            pass
