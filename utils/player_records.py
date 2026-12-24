"""Player identity and record helpers."""

import math
from datetime import datetime, timedelta, timezone

from utils.annual_caps import preserve_cap_metadata


def name_key(value):
    return " ".join(value.split()).casefold() if isinstance(value, str) else ""


def player_names(player):
    previous = player.get("previous_names")
    if previous is None or (isinstance(previous, float) and math.isnan(previous)):
        previous = []
    if not isinstance(previous, list):
        raise ValueError("Player name history has an unexpected format.")
    return [player.get("name", "")] + previous


def player_nicknames(player):
    return [player.get(f"Nick{number}") for number in range(1, 5)]


def merge_player_record(previous, incoming):
    record = dict(previous or {})
    preserved = preserve_cap_metadata(previous, incoming)
    for field in ("handicap_cap_year", "handicap_cap_history", "handicap_cap_drafts"):
        if field not in preserved:
            record.pop(field, None)
    record.update(preserved)
    if previous:
        record["archived"] = bool(previous.get("archived"))
        names = list(previous.get("previous_names") or [])
        old_name = str(previous.get("name") or "").strip()
        new_name = str(incoming.get("name") or "").strip()
        current_keys = {name_key(value) for value in [new_name] + player_nicknames(record)}
        for value in [old_name] + player_nicknames(previous):
            if name_key(value) and name_key(value) not in current_keys:
                if name_key(value) not in {name_key(name) for name in names}:
                    names.append(value)
        names = [name for name in names if name_key(name) not in current_keys]
        if names:
            record["previous_names"] = names
        else:
            record.pop("previous_names", None)
    return record


def validate_player_record(record, players, position=None):
    name = str(record.get("name") or "").strip()
    membership = str(record.get("membership") or "").strip()
    if not name or len(name) > 120 or any(ord(char) < 32 for char in name):
        raise ValueError("Enter a player name between 1 and 120 characters.")
    if len(membership) > 32 or any(ord(char) < 32 for char in membership):
        raise ValueError("Enter an HNA membership number of at most 32 characters.")
    names = {name_key(value) for value in player_names(record) if name_key(value)}
    original = players[position] if position is not None else {}
    old_nicknames = {name_key(value) for value in player_nicknames(original)}
    new_nicknames = {
        name_key(value) for value in player_nicknames(record)
        if name_key(value) and name_key(value) not in old_nicknames
    }
    for index, other in enumerate(players):
        if index == position:
            continue
        other_membership = str(other.get("membership") or "").strip()
        if membership and membership.casefold() == other_membership.casefold():
            raise ValueError("This HNA membership number is already assigned to a player.")
        other_names = {
            name_key(value) for value in player_names(other) + player_nicknames(other)
            if name_key(value)
        }
        if (names | new_nicknames).intersection(other_names):
            raise ValueError("This name is already associated with another player.")


def _name_owners(players):
    owners = {}
    for player in players:
        official = str(player.get("name") or "").strip()
        if not official:
            continue
        for value in player_names(player) + player_nicknames(player):
            key = name_key(value)
            if key:
                owners.setdefault(key, set()).add(official)
    return owners


def player_name_map(players):
    owners = _name_owners(players)
    return {key: next(iter(names)) for key, names in owners.items() if len(names) == 1}


def ambiguous_player_names(players):
    return {key for key, names in _name_owners(players).items() if len(names) > 1}


def ambiguous_recorded_names(values, players):
    ambiguous = ambiguous_player_names(players)
    return sorted({
        value.strip() for value in values
        if isinstance(value, str) and name_key(value) in ambiguous
    })


def resolve_player_name(value, names):
    return names.get(name_key(value), value)


def blocked_archived_players(names, players, recorded_names, round_month):
    aliases = player_name_map(players)
    ambiguous = ambiguous_player_names(players)
    recorded = {name_key(resolve_player_name(name, aliases)) for name in recorded_names}
    archived = [player for player in players if player.get("archived")]
    blocked = []
    for name in names:
        key = name_key(name)
        matches = [
            player for player in archived
            if key and key in {
                name_key(alias) for alias in player_names(player) + player_nicknames(player)
            }
        ]
        if not matches:
            continue
        if key not in ambiguous and name_key(resolve_player_name(name, aliases)) in recorded:
            continue
        earlier = bool(round_month)
        for player in matches:
            stamp = player.get("archived_at")
            if not stamp:
                earlier = False
                break
            try:
                archived_at = datetime.fromisoformat(stamp)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid archive date for {player.get('name')}.") from exc
            if archived_at.tzinfo is None:
                raise ValueError(f"Archive date for {player.get('name')} has no timezone.")
            local = archived_at.astimezone(timezone(timedelta(hours=2)))
            if not round_month or (round_month.year, round_month.month) >= (local.year, local.month):
                earlier = False
                break
        if not earlier:
            blocked.append(name)
    return blocked


def find_account_player(players, user):
    key = name_key(user.get("name"))
    name_matches = [
        player for player in players
        if key and key in {name_key(value) for value in player_names(player)}
    ]
    if len(name_matches) > 1:
        return None
    membership = str(user.get("hna_number") or "").strip().casefold()
    if membership:
        matches = [
            player for player in players
            if str(player.get("membership") or "").strip().casefold() == membership
        ]
        if len(matches) == 1:
            if name_matches and matches[0] is not name_matches[0]:
                return None
            return matches[0]
        if len(matches) > 1:
            return None
    return name_matches[0] if name_matches else None
