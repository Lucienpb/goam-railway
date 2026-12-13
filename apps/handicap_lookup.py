import io
import json
import math
from datetime import datetime
from zipfile import BadZipFile

import pandas as pd
import streamlit as st
from openpyxl.utils.exceptions import InvalidFileException

from utils.handicap_calculator import calculate_course_handicap, render_course_tee_selector
from utils.handicap_scraper import HandicapLookupError, handicap_session, lookup_handicap
from utils.storage import complete_handicap_lookup_run, create_handicap_lookup_run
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
    value = calculate_course_handicap(
        index, tee["Slope Rating"], tee["Course Rating"], tee["Par"]
    )
    return round(value) if value is not None else None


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
    course_handicap = _course_handicap(index, tee)
    if course_handicap is not None:
        st.metric("Course Handicap", course_handicap)
    elif index is not None and tee is not None:
        st.warning("Course handicap could not be calculated for the selected tee.")


def _batch_columns(frame):
    columns = {str(column).strip().lower(): column for column in frame.columns}
    member = next((column for name, column in columns.items() if "member" in name), None)
    cap = next((column for name, column in columns.items() if "cap" in name), None)
    name = next((column for name, column in columns.items() if "name" in name), None)
    if member is None or cap is None:
        raise ValueError("Excel must contain membership and cap columns.")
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
        member_col, cap_col, name_col = _batch_columns(frame)
    except (ValueError, UnicodeError, BadZipFile, InvalidFileException, OSError) as exc:
        st.error(f"Cannot read the player spreadsheet: {exc}")
        return

    run_id = create_handicap_lookup_run(_spreadsheet_rows(frame))
    results = []
    progress = st.progress(0)
    try:
        with handicap_session(username.strip(), password) as page:
            for position, (_, row) in enumerate(frame.iterrows(), start=1):
                fallback = row[name_col] if name_col is not None else None
                results.append(_batch_row(page, row[member_col], row[cap_col], fallback, tee))
                progress.progress(position / len(frame))
    except HandicapLookupError as exc:
        complete_handicap_lookup_run(run_id, results, "failed")
        st.error(str(exc))
        st.caption(f"Failed batch run #{run_id} was saved to PostgreSQL history.")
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
