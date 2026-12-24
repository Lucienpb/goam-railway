import math
from datetime import datetime, timezone

import pandas as pd
import streamlit as st

from utils.player_records import merge_player_record, validate_player_record
from utils.storage import ConcurrentUpdateError, read_document, save_versioned


def _save_players(players, version, message):
    try:
        save_versioned("data/players.json", players, sha=version)
    except ConcurrentUpdateError:
        st.error("Player data changed in another session. Reload and retry.")
        return
    st.session_state["player_manager_message"] = message
    st.rerun()


def _player_fields(player):
    name = st.text_input("Full name", value=player.get("name") or "")
    membership = st.text_input("HNA membership number (optional)", value=player.get("membership") or "")
    team = st.text_input("Team (optional)", value=player.get("team") or "")
    email = st.text_input("Email (optional)", value=player.get("email") or "")
    current_cap = player.get("handicap_index")
    cap = st.number_input(
        "Handicap Index Cap (optional)",
        value=float(current_cap) if current_cap is not None else None,
        step=0.1,
        format="%.1f",
    )
    nicknames = {
        f"Nick{number}": st.text_input(f"Nickname {number} (optional)", value=player.get(f"Nick{number}") or "")
        for number in range(1, 5)
    }
    return {
        "name": name.strip(),
        "membership": membership.strip(),
        "team": team.strip(),
        "email": email.strip().lower(),
        "handicap_index": cap,
        **{key: value.strip() for key, value in nicknames.items()},
    }


def _player_label(players, index):
    player = players[index]
    membership = player.get("membership") or "no HNA number"
    status = "Archived" if player.get("archived") else "Active"
    return f"{player.get('name') or 'Unnamed'} — {membership} ({status})"


def show_user_data_page():
    st.title("Player Manager")
    players, version = read_document("data/players.json")
    if players is None:
        players = []
    if not isinstance(players, list) or not all(isinstance(player, dict) for player in players):
        st.error("Player data has an unexpected format.")
        return

    st.caption(
        "Manage player records separately from login accounts. Archived players keep "
        "their login and history but are excluded from new pairings, score entry and cap updates."
    )
    st.caption(
        "Changing a name preserves recorded history. Changing a cap or HNA number "
        "requires the annual cap to be confirmed again."
    )
    if message := st.session_state.pop("player_manager_message", None):
        st.success(message)
    action = st.radio(
        "Player action", ["Add player", "Edit player", "Archive player", "Restore player"],
        horizontal=True,
    )

    if action == "Add player":
        with st.form("add_player_form", clear_on_submit=True):
            incoming = _player_fields({})
            submitted = st.form_submit_button("Create player")
        if submitted:
            try:
                record = merge_player_record(None, incoming)
                validate_player_record(record, players)
                if record["handicap_index"] is not None and not math.isfinite(record["handicap_index"]):
                    raise ValueError("Handicap Index Cap must be a finite number.")
                _save_players(players + [record], version, f"{record['name']} was created.")
            except ValueError as exc:
                st.error(str(exc))

    elif action == "Edit player":
        if not players:
            st.info("There are no players to edit.")
        else:
            selected = st.selectbox(
                "Player to edit", range(len(players)),
                format_func=lambda index: _player_label(players, index),
            )
            with st.form(f"edit_player_form_{selected}"):
                incoming = _player_fields(players[selected])
                submitted = st.form_submit_button("Save player")
            if submitted:
                try:
                    record = merge_player_record(players[selected], incoming)
                    validate_player_record(record, players, selected)
                    if record["handicap_index"] is not None and not math.isfinite(record["handicap_index"]):
                        raise ValueError("Handicap Index Cap must be a finite number.")
                    updated = list(players)
                    updated[selected] = record
                    _save_players(updated, version, f"{record['name']} was updated.")
                except ValueError as exc:
                    st.error(str(exc))

    else:
        restoring = action == "Restore player"
        choices = [
            index for index, player in enumerate(players)
            if bool(player.get("archived")) == restoring
        ]
        if not choices:
            st.info("There are no players available for this action.")
        else:
            selected = st.selectbox(
                "Player", choices, key=f"{action}_selection",
                format_func=lambda index: _player_label(players, index),
            )
            confirm = st.checkbox("Confirm this change", key=f"{action}_confirm")
            if st.button(action, disabled=not confirm, key=f"{action}_button"):
                try:
                    if restoring:
                        validate_player_record(players[selected], players, selected)
                    updated = list(players)
                    updated[selected] = {**players[selected], "archived": not restoring}
                    if not restoring:
                        updated[selected]["archived_at"] = datetime.now(timezone.utc).isoformat()
                    verb = "restored" if restoring else "archived"
                    _save_players(updated, version, f"{players[selected].get('name')} was {verb}.")
                except ValueError as exc:
                    st.error(str(exc))

    st.subheader("Players")
    search = st.text_input("Search by name, HNA number, team or email")
    rows = []
    for player in players:
        values = [player.get(key) or "" for key in ("name", "membership", "team", "email")]
        if search and not any(search.casefold() in str(value).casefold() for value in values):
            continue
        rows.append({
            "Name": player.get("name"),
            "HNA number": player.get("membership"),
            "Team": player.get("team"),
            "HI cap": player.get("handicap_index"),
            "Status": "Archived" if player.get("archived") else "Active",
        })
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    else:
        st.info("No matching players.")
