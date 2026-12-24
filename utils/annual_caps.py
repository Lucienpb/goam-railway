"""Helpers for recording and validating annual GOAM handicap caps."""

import math
from datetime import datetime, timedelta, timezone


CAPS_START_YEAR = 2027
_CAP_FIELDS = ("handicap_cap_year", "handicap_cap_history", "handicap_cap_drafts")


def current_goam_date():
    return datetime.now(timezone(timedelta(hours=2))).date()


def current_goam_year():
    return current_goam_date().year


def confirmed_cap(player, year):
    if player.get("handicap_cap_year") != year:
        return None
    try:
        cap = float(player["handicap_index"])
    except (KeyError, TypeError, ValueError):
        return None
    return cap if math.isfinite(cap) else None


def preserve_cap_metadata(previous, incoming):
    """Keep annual history during player imports and invalidate changed caps."""
    result = dict(incoming)
    if not previous:
        return result
    for field in _CAP_FIELDS:
        if field in previous:
            result[field] = previous[field]
    if (
        incoming.get("handicap_index") != previous.get("handicap_index")
        or incoming.get("membership") != previous.get("membership")
    ):
        result.pop("handicap_cap_year", None)
    if incoming.get("membership") != previous.get("membership"):
        result.pop("handicap_cap_drafts", None)
    return result


def apply_cap_updates(players, updates, year, recorded_at, username, provisional=False):
    updated = list(players)
    for position, cap, source in updates:
        if not math.isfinite(cap):
            raise ValueError("A handicap cap must be a finite number.")
        player = dict(updated[position])
        drafts = dict(player.get("handicap_cap_drafts", {}))
        record = {
            "cap": cap,
            "source": source,
            "recorded_at": recorded_at,
            "recorded_by": username,
        }
        if provisional:
            drafts[str(year)] = record
            player["handicap_cap_drafts"] = drafts
            updated[position] = player
            continue
        history = list(player.get("handicap_cap_history", []))
        if not history and player.get("handicap_index") is not None:
            history.append({
                "year": player.get("handicap_cap_year"),
                "cap": player["handicap_index"],
                "source": "previous",
            })
        history.append({"year": year, **record})
        player["handicap_index"] = cap
        player["handicap_cap_year"] = year
        player["handicap_cap_history"] = history
        drafts.pop(str(year), None)
        if drafts:
            player["handicap_cap_drafts"] = drafts
        else:
            player.pop("handicap_cap_drafts", None)
        updated[position] = player
    return updated


def player_caps_by_membership(players, year):
    caps = {}
    for player in players:
        membership = str(player.get("membership") or "").strip()
        if not membership:
            continue
        if membership in caps:
            caps[membership] = None
        else:
            caps[membership] = (player, confirmed_cap(player, year))
    return caps
