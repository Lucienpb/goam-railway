import io
import json
import math
from datetime import datetime
from zipfile import BadZipFile

import pandas as pd
import streamlit as st
from openpyxl.utils.exceptions import InvalidFileException

from utils.handicap_calculator import render_course_tee_selector
from utils.handicap_math import calculate_rounded_course_handicap
from utils.handicap_scraper import HandicapLookupError, handicap_session, lookup_handicap
from utils.annual_caps import CAPS_START_YEAR, current_goam_year, player_caps_by_membership
from utils.storage import complete_handicap_lookup_run, create_handicap_lookup_run, read_document
from utils.spreadsheet_utils import read_uploaded_table


def _course_tee(course_data, key):
    if course_data is None or course_data.empty:
        st.info("Course data is unavailable; course handicaps will not be calculated.")
        return None
    _, _, tee = render_course_tee_selector(course_data, key)
    return tee


def _course_handicap(index, tee):
    if index is None or tee is None:
        return None
    return calculate_rounded_course_handicap(
        index, tee["Slope Rating"], tee["Course Rating"], tee["Par"]
    )


def show_single_lookup(course_data):
    st.header("Single Player Lookup")
    tee = _course_tee(course_data, "single")
    with st.form("handicap_single", clear_on_submit=True):
        username = st.text_input("HNA Membership Number")
        password = st.text_input("HNA Password", type="password")
        member = st.text_input("Player Membership Number")
        submitted = st.form_submit_button("Search Player")
    if not submitted:
        return
    if not username.strip() or not password or not member.strip():
        st.error("Enter your HNA credentials and the player's membership number.")
        return
    with st.spinner("Looking up the player on HNA..."):
        try:
            with handicap_session(username.strip(), password) as page:
                name, index = lookup_handicap(page, member.strip())
        except HandicapLookupError as exc:
            st.error(str(exc))
            return
    st.success("Player found.")
    st.write(f"**Name:** {name}")
    st.write(f"**Handicap index:** {index if index is not None else 'Pending'}")
    final_index = index
    year = current_goam_year()
    if year >= CAPS_START_YEAR:
        players, _ = read_document("data/players.json")
        if not isinstance(players, list):
            st.error("Player data is unavailable; the annual cap cannot be verified.")
            return
        match = player_caps_by_membership(players, year).get(member.strip())
        if match is None or match[1] is None:
            st.warning(f"No uniquely matched player with a confirmed {year} cap; GOAM handicap not calculated.")
            return
        cap = match[1]
        st.write(f"**{year} GOAM index cap:** {cap}")
        if index is not None:
            final_index = min(index, cap)
            st.write(f"**GOAM handicap index:** {final_index}")
    course_handicap = _course_handicap(final_index, tee)
    if course_handicap is not None:
        st.metric("Course Handicap", course_handicap)
    elif index is not None and tee is not None:
        st.warning("Course handicap could not be calculated for the selected tee.")


def _batch_columns(frame, require_cap=True):
    columns = {str(column).strip().lower(): column for column in frame.columns}
    member = next((column for name, column in columns.items() if "member" in name), None)
    cap = next((column for name, column in columns.items() if "cap" in name), None)
    name = next((column for name, column in columns.items() if "name" in name), None)
    if member is None or (require_cap and cap is None):
        raise ValueError(
            "Excel must contain membership and cap columns."
            if require_cap else "Excel must contain a membership column."
        )
    if frame.empty:
        raise ValueError("The Excel file contains no player rows.")
    return member, cap, name


def _spreadsheet_rows(frame):
    credential_terms = (
        "password",
        "passcode",
        "credential",
        "secret",
        "username",
        "user name",
        "user",
        "login",
    )
    columns = [
        column
        for column in frame.columns
        if not any(term in str(column).strip().lower() for term in credential_terms)
    ]
    return json.loads(frame.loc[:, columns].to_json(orient="records", date_format="iso"))


def _batch_row(page, member, cap, fallback_name, tee):
    member = "" if pd.isna(member) else str(member).strip()
    fallback_name = "" if pd.isna(fallback_name) else str(fallback_name).strip()
    result = {
        "membership": member,
        "name": fallback_name,
        "handicap_index_scraped": None,
        "cap": cap,
        "final_index": None,
        "course_handicap": None,
        "status": "",
    }
    if not member:
        result["status"] = "Missing membership number."
        return result
    try:
        cap_value = float(cap)
        if not math.isfinite(cap_value):
            raise ValueError
    except (ValueError, TypeError):
        result["status"] = "Invalid or missing cap."
        return result
    result["cap"] = cap_value
    try:
        name, index = lookup_handicap(page, member)
    except HandicapLookupError as exc:
        result["status"] = str(exc)
        return result
    result["name"] = name
    result["handicap_index_scraped"] = index
    if index is None:
        result["status"] = "Handicap index pending; no capped value calculated."
        return result
    result["final_index"] = min(index, cap_value)
    result["course_handicap"] = _course_handicap(result["final_index"], tee)
    if tee is not None and result["course_handicap"] is None:
        result["status"] = "Course handicap could not be calculated for the selected tee."
    else:
        result["status"] = "OK"
    return result


def show_batch_lookup(course_data):
    st.header("Batch Handicap Lookup")
    tee = _course_tee(course_data, "batch")
    year = current_goam_year()
    annual_caps = year >= CAPS_START_YEAR
    if annual_caps:
        st.caption(
            f"Upload an Excel or CSV file with membership numbers. Confirmed {year} "
            "GOAM caps are used; any spreadsheet cap column is ignored."
        )
    else:
        st.caption("Upload an Excel or CSV file with membership and cap columns; an optional name column is supported.")
    with st.form("handicap_batch", clear_on_submit=True):
        username = st.text_input("HNA Membership Number")
        password = st.text_input("HNA Password", type="password")
        uploaded = st.file_uploader("Player spreadsheet", type=["xlsx", "csv"])
        submitted = st.form_submit_button("Process All")
    if not submitted:
        return
    if not username.strip() or not password or uploaded is None:
        st.error("Enter your HNA credentials and select an Excel or CSV file.")
        return
    try:
        frame = read_uploaded_table(uploaded)
        member_col, cap_col, name_col = _batch_columns(frame, require_cap=not annual_caps)
    except (ValueError, UnicodeError, BadZipFile, InvalidFileException, OSError) as exc:
        st.error(f"Cannot read the player spreadsheet: {exc}")
        return

    caps = {}
    caps_version = None
    if annual_caps:
        players, caps_version = read_document("data/players.json")
        if not isinstance(players, list):
            st.error("Player data is unavailable; annual caps cannot be verified.")
            return
        caps = player_caps_by_membership(players, year)

    run_id = create_handicap_lookup_run(_spreadsheet_rows(frame))
    results = []
    progress = st.progress(0)
    try:
        with handicap_session(username.strip(), password) as page:
            for position, (_, row) in enumerate(frame.iterrows(), start=1):
                fallback = row[name_col] if name_col is not None else None
                member = "" if pd.isna(row[member_col]) else str(row[member_col]).strip()
                if annual_caps and (member not in caps or caps[member] is None or caps[member][1] is None):
                    result = {
                        "membership": member,
                        "name": "" if pd.isna(fallback) else str(fallback).strip(),
                        "handicap_index_scraped": None,
                        "cap": None,
                        "final_index": None,
                        "course_handicap": None,
                        "status": f"No uniquely matched player with a confirmed {year} cap.",
                    }
                else:
                    cap = caps[member][1] if annual_caps else row[cap_col]
                    result = _batch_row(page, member, cap, fallback, tee)
                results.append(result)
                progress.progress(position / len(frame))
    except HandicapLookupError as exc:
        complete_handicap_lookup_run(run_id, results, "failed")
        st.error(str(exc))
        st.caption(f"Failed batch run #{run_id} was saved to PostgreSQL history.")
        return

    if annual_caps:
        _, current_version = read_document("data/players.json")
        if current_version != caps_version or current_goam_year() != year:
            complete_handicap_lookup_run(run_id, results, "failed")
            st.error("Player data or the year changed during lookup. Run the batch again.")
            return

    output = pd.DataFrame(results)
    stored_results = json.loads(output.to_json(orient="records", date_format="iso"))
    complete_handicap_lookup_run(run_id, stored_results, "completed")
    failures = sum(row["status"] != "OK" for row in results)
    if failures:
        st.warning(f"{failures} player(s) could not be fully processed. Check the status column.")
    else:
        st.success(f"Processed {len(results)} player(s).")
    st.caption(f"Batch run #{run_id} was saved to PostgreSQL history.")
    st.dataframe(output)
    excel = io.BytesIO()
    with pd.ExcelWriter(excel, engine="xlsxwriter", engine_kwargs={"options": {"strings_to_formulas": False}}) as writer:
        output.to_excel(writer, index=False)
    st.download_button(
        "Download Results",
        data=excel.getvalue(),
        file_name=f"GOAM_HI_{datetime.now().strftime('%Y%m')}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        on_click="ignore",
    )
