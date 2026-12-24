import math
from datetime import datetime, timezone

import pandas as pd
import streamlit as st

from utils.annual_caps import (
    CAPS_START_YEAR, apply_cap_updates, confirmed_cap, current_goam_date,
)
from utils.handicap_scraper import HandicapLookupError, handicap_session, lookup_handicap
from utils.storage import ConcurrentUpdateError, read_document, save_versioned


_PREVIEW = "annual_cap_preview"
_EDITOR = "annual_cap_editor"


def _pending_players(players, year):
    return [
        (position, player)
        for position, player in enumerate(players)
        if not player.get("archived") and confirmed_cap(player, year) is None
    ]


def _prepare_preview(players, version, year, page=None, provisional=False, on_progress=None):
    pending = _pending_players(players, year)
    memberships = [
        str(player.get("membership") or "").strip() for _, player in pending
    ]
    all_memberships = [
        str(player.get("membership") or "").strip() for player in players
    ]
    rows = []
    for (position, player), membership in zip(pending, memberships):
        result = {
            "position": position,
            "name": str(player.get("name") or ""),
            "membership": membership,
            "hna_name": "",
            "status": "Enter a cap manually.",
            "cap": None,
            "draft": player.get("handicap_cap_drafts", {}).get(str(year), {}).get("cap"),
        }
        if page is not None:
            if not membership:
                result["status"] = "Missing membership number."
            elif all_memberships.count(membership) != 1:
                result["status"] = "Duplicate membership number."
            else:
                try:
                    name, index = lookup_handicap(page, membership)
                except HandicapLookupError as exc:
                    result["status"] = str(exc)
                else:
                    result["hna_name"] = name
                    result["cap"] = index
                    result["status"] = "Review HNA name and index." if index is not None else "HNA index pending."
        rows.append(result)
        if on_progress is not None:
            on_progress(len(rows), len(pending))
    return {
        "players": players,
        "version": version,
        "year": year,
        "provisional": provisional,
        "rows": rows,
        "prepared_at": datetime.now(timezone.utc).isoformat(),
    }


def show_annual_caps_page():
    st.title("Annual Handicap Index Caps")
    today = current_goam_date()
    years = [today.year] if today.year >= CAPS_START_YEAR else []
    if today.month >= 11 and today.year + 1 >= CAPS_START_YEAR:
        years.append(today.year + 1)
    if not years:
        st.info(f"Provisional {CAPS_START_YEAR} caps can be prepared from November {CAPS_START_YEAR - 1}.")
        return
    year = st.selectbox("Cap year", years)
    provisional = year > today.year or (today.month, today.day) < (1, 31)
    if provisional:
        st.info(
            f"{year} caps are provisional. You can refresh them until 31 January {year}; "
            "they do not replace the current cap. On or after 31 January, retrieve and "
            "confirm the current HNA index to set the final cap."
        )
    else:
        st.info(
            f"Set {year} caps from each player's current HNA index. A lookup uses "
            "the index available at the time it runs, not a historical index."
        )
        st.caption(
            "Players joining later use their index when they join. Saved caps are not "
            "looked up again; correct an existing cap in Player Manager before preparing it again."
        )
    players, version = read_document("data/players.json")
    if not isinstance(players, list) or not players:
        st.warning("No player records are available.")
        return
    pending = _pending_players(players, year)
    st.write(f"{len(pending)} player(s) need a confirmed {year} cap.")
    if message := st.session_state.pop("annual_cap_message", None):
        st.success(message)
    if not pending:
        return

    if provisional:
        st.dataframe(pd.DataFrame([
            {
                "Player": player.get("name", ""),
                "Membership": player.get("membership", ""),
                "Provisional cap": player.get("handicap_cap_drafts", {}).get(str(year), {}).get("cap"),
                "Recorded at (UTC)": player.get("handicap_cap_drafts", {}).get(str(year), {}).get("recorded_at"),
            }
            for _, player in pending
        ]), hide_index=True)

    with st.form("annual_cap_lookup", clear_on_submit=True):
        username = st.text_input("HNA Membership Number")
        password = st.text_input("HNA Password", type="password")
        lookup = st.form_submit_button("Retrieve pending caps from HNA")
    if lookup:
        st.session_state.pop(_PREVIEW, None)
        st.session_state.pop(_EDITOR, None)
        if not username.strip() or not password:
            st.error("Enter your HNA credentials.")
        else:
            try:
                with st.spinner("Looking up pending players on HNA..."):
                    with handicap_session(username.strip(), password) as page:
                        progress = st.progress(0, text=f"Processed 0 of {len(pending)} players")
                        preview = _prepare_preview(
                            players, version, year, page, provisional,
                            on_progress=lambda done, total: progress.progress(
                                done / total, text=f"Processed {done} of {total} players"
                            ),
                        )
            except HandicapLookupError as exc:
                st.error(str(exc))
            else:
                st.session_state[_PREVIEW] = preview
                st.session_state.pop(_EDITOR, None)

    if st.button("Prepare manual cap entries"):
        st.session_state[_PREVIEW] = _prepare_preview(players, version, year, provisional=provisional)
        st.session_state.pop(_EDITOR, None)

    preview = st.session_state.get(_PREVIEW)
    if not preview:
        return
    if (preview["year"] != year or preview["version"] != version
            or preview["provisional"] != provisional):
        st.warning("Player data or the year changed. Prepare the cap update again.")
        return
    st.subheader("Review proposed caps")
    st.caption("Check HNA names carefully. Leave a cap blank to retry or enter it later.")
    st.caption(f"Prepared at {preview['prepared_at']} (UTC).")
    rows = preview["rows"]
    frame = pd.DataFrame([
        {
            "Player": row["name"],
            "Membership": row["membership"],
            "HNA name": row["hna_name"],
            "Existing draft": row["draft"],
            "Status": row["status"],
            "Proposed cap": row["cap"],
        }
        for row in rows
    ])
    frame["Proposed cap"] = pd.to_numeric(frame["Proposed cap"], errors="raise").astype(float)
    edited = st.data_editor(
        frame,
        key=_EDITOR,
        hide_index=True,
        disabled=["Player", "Membership", "HNA name", "Existing draft", "Status"],
        column_config={"Proposed cap": st.column_config.NumberColumn(format="%.1f")},
    )
    if st.button("Confirm and save entered caps"):
        updates = []
        for row, value in zip(rows, edited["Proposed cap"]):
            if pd.isna(value):
                continue
            cap = float(value)
            if not math.isfinite(cap):
                st.error(f"Invalid cap for {row['name']}.")
                return
            source = "hna" if row["cap"] is not None and cap == row["cap"] else "manual"
            updates.append((row["position"], cap, source))
        if not updates:
            st.error("Enter or retrieve at least one cap before saving.")
            return
        updated = apply_cap_updates(
            preview["players"], updates, year, datetime.now(timezone.utc).isoformat(),
            st.session_state.username, provisional=provisional,
        )
        try:
            save_versioned("data/players.json", updated, sha=preview["version"])
        except ConcurrentUpdateError:
            st.error("Player data changed. Prepare the cap update again.")
            return
        st.session_state.pop(_PREVIEW, None)
        st.session_state.pop(_EDITOR, None)
        kind = "provisional cap(s)" if provisional else "confirmed cap(s)"
        st.session_state["annual_cap_message"] = (
            f"Saved {len(updates)} {kind}. Remaining players can be retried or entered manually."
        )
        st.rerun()
