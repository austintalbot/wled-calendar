"""Google Calendar Secret iCal URL and ICS holiday feed parser & matcher."""

from __future__ import annotations

import difflib
import re
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import recurring_ical_events
from icalendar import Calendar

from backend.importers.safe_http import safe_fetch_text

TAG_PATTERN = re.compile(r"(?:\[wled:\s*([^\]]+)\]|#wled:([A-Za-z0-9 _-]+))", re.IGNORECASE)

DEFAULT_KEYWORD_MAP = {
    "christmas": ["christmas", "xmas"],
    "halloween": ["halloween", "spooky"],
    "thanksgiving": ["thanksgiving", "harvest", "autumn"],
    "independence day": ["july 4", "4th of july", "fireworks", "patriotic"],
    "new year": ["new year", "champagne"],
    "valentine": ["valentine", "rose"],
    "st. patrick": ["st. patrick", "emerald", "shamrock"],
    "easter": ["easter", "pastel", "spring"],
    "birthday": ["birthday", "party", "rainbow"],
    "game day": ["game day", "stadium"],
}


def _normalize_label(text: str) -> str:
    """Normalize an event or effect title for loose matching."""
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def match_event_to_effect(
    summary: str,
    description: str,
    effects: list[dict[str, Any]],
    keyword_overrides: dict[str, int] | None = None,
    match_titles_directly: bool = False,
) -> tuple[int | None, str | None]:
    """Match a calendar event to a saved effect via tag, keyword, direct title, or holiday rules."""
    combined_text = f"{summary}\n{description}"

    # 1. Explicit [wled: Effect Name] or #wled:EffectName tag
    tag_match = TAG_PATTERN.search(combined_text)
    if tag_match:
        target = (tag_match.group(1) or tag_match.group(2) or "").strip().lower()
        for eff in effects:
            if eff["name"].lower() == target:
                return eff["id"], f"tag:{target}"
        for eff in effects:
            if target and target in eff["name"].lower():
                return eff["id"], f"tag:{target}"
        norm_target = _normalize_label(target)
        if norm_target:
            best_eff: dict[str, Any] | None = None
            best_score = 0.0
            for eff in effects:
                score = difflib.SequenceMatcher(None, norm_target, _normalize_label(eff["name"])).ratio()
                if score > best_score:
                    best_score = score
                    best_eff = eff
            if best_eff and best_score >= 0.72:
                return best_eff["id"], f"tag:{target}"

    lower_text = combined_text.lower()

    # 2. User-configured feed keyword overrides
    if keyword_overrides:
        valid_ids = {eff["id"] for eff in effects}
        # Match longer / more specific keywords first
        for kw, eff_id in sorted(keyword_overrides.items(), key=lambda kv: len(kv[0]), reverse=True):
            cleaned_kw = kw.strip().lower()
            if cleaned_kw and eff_id in valid_ids and cleaned_kw in lower_text:
                return eff_id, f"keyword:{kw}"

    # 3. Direct event title matching ("Dedicated WLED Calendar" mode)
    if match_titles_directly and summary.strip():
        norm_summary = _normalize_label(summary)
        if norm_summary:
            # 3a. Exact normalized title match
            for eff in effects:
                if _normalize_label(eff["name"]) == norm_summary:
                    return eff["id"], f"title:{eff['name']}"

            # 3b. Substring match (prefer longest effect name match)
            substr_candidates: list[tuple[int, dict[str, Any]]] = []
            for eff in effects:
                norm_eff = _normalize_label(eff["name"])
                if not norm_eff:
                    continue
                if norm_eff in norm_summary or (len(norm_summary) >= 4 and norm_summary in norm_eff):
                    substr_candidates.append((len(norm_eff), eff))
            if substr_candidates:
                substr_candidates.sort(key=lambda item: item[0], reverse=True)
                winner = substr_candidates[0][1]
                return winner["id"], f"title:{winner['name']}"

            # 3c. Fuzzy similarity match
            best_eff = None
            best_ratio = 0.0
            for eff in effects:
                norm_eff = _normalize_label(eff["name"])
                if not norm_eff:
                    continue
                ratio = difflib.SequenceMatcher(None, norm_summary, norm_eff).ratio()
                if ratio > best_ratio:
                    best_ratio = ratio
                    best_eff = eff
            if best_eff and best_ratio >= 0.74:
                return best_eff["id"], f"title_fuzzy:{best_eff['name']}"

    # 4. Built-in holiday / celebration keyword matching against saved effects
    for trigger_kw, effect_needles in DEFAULT_KEYWORD_MAP.items():
        if trigger_kw in lower_text:
            for eff in effects:
                eff_name = eff["name"].lower()
                eff_tags = " ".join(eff.get("tags", [])).lower()
                if any(n in eff_name or n in eff_tags for n in effect_needles):
                    return eff["id"], f"auto:{trigger_kw}"

    return None, None


def parse_ics_events(
    ics_text: str,
    tz_name: str,
    effects: list[dict[str, Any]],
    keyword_overrides: dict[str, int] | None = None,
    window_days_back: int = 30,
    window_days_forward: int = 365,
    match_titles_directly: bool = False,
) -> list[dict[str, Any]]:
    """Parse an ICS string (expanding recurring events) into normalized event dicts."""
    cal = Calendar.from_ical(ics_text)
    tz = ZoneInfo(tz_name)
    now_local = datetime.now(tz)
    start_bound = (now_local - timedelta(days=window_days_back)).date()
    end_bound = (now_local + timedelta(days=window_days_forward)).date()

    expanded = recurring_ical_events.of(cal).between(start_bound, end_bound)
    parsed: list[dict[str, Any]] = []

    for component in expanded:
        uid = str(component.get("UID", ""))
        summary = str(component.get("SUMMARY", "Untitled Event"))
        description = str(component.get("DESCRIPTION", ""))
        dtstart_prop = component.get("DTSTART")
        dtend_prop = component.get("DTEND")
        if not dtstart_prop:
            continue

        raw_start = dtstart_prop.dt
        raw_end = dtend_prop.dt if dtend_prop else raw_start
        is_all_day = isinstance(raw_start, date) and not isinstance(raw_start, datetime)

        if is_all_day:
            start_dt = datetime.combine(raw_start, time.min, tzinfo=tz)
            if isinstance(raw_end, date) and not isinstance(raw_end, datetime):
                end_dt = datetime.combine(raw_end, time.min, tzinfo=tz)
            else:
                end_dt = start_dt + timedelta(days=1)
        else:
            start_dt = raw_start.replace(tzinfo=tz) if raw_start.tzinfo is None else raw_start.astimezone(tz)
            if isinstance(raw_end, datetime):
                end_dt = raw_end.replace(tzinfo=tz) if raw_end.tzinfo is None else raw_end.astimezone(tz)
            else:
                end_dt = start_dt + timedelta(hours=1)

        matched_id, match_source = match_event_to_effect(
            summary=summary,
            description=description,
            effects=effects,
            keyword_overrides=keyword_overrides,
            match_titles_directly=match_titles_directly,
        )

        parsed.append(
            {
                "uid": uid or f"{summary}-{start_dt.isoformat()}",
                "summary": summary,
                "description": description,
                "start_dt": start_dt.isoformat(),
                "end_dt": end_dt.isoformat(),
                "is_all_day": is_all_day,
                "matched_effect_id": matched_id,
                "match_source": match_source,
            }
        )

    return parsed


async def fetch_and_parse_ics(
    url: str,
    tz_name: str,
    effects: list[dict[str, Any]],
    keyword_overrides: dict[str, int] | None = None,
    match_titles_directly: bool = False,
) -> list[dict[str, Any]]:
    """Download an ICS / Google Calendar Secret iCal URL and parse events."""
    ics_text = await safe_fetch_text(url.strip())

    return parse_ics_events(
        ics_text=ics_text,
        tz_name=tz_name,
        effects=effects,
        keyword_overrides=keyword_overrides,
        match_titles_directly=match_titles_directly,
    )
