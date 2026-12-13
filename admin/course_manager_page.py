import math

import pandas as pd
import streamlit as st

from utils.storage import ConcurrentUpdateError, read_document, save_versioned


TEE_COLUMNS = ["Tee", "Slope", "Rating", "Par"]


def _is_blank(value):
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return bool(pd.isna(value))


def _coordinate(value, label, minimum, maximum):
    if _is_blank(value):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a number.") from exc
    if not math.isfinite(result) or not minimum <= result <= maximum:
        raise ValueError(f"{label} must be between {minimum} and {maximum}.")
    return result


def _positive_number(value, label):
    if _is_blank(value):
        raise ValueError(f"{label} is required.")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a number.") from exc
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f"{label} must be a positive number.")
    return result


def _course_tees(rows):
    tees = {}
    seen_names = set()
    for row in rows.to_dict("records"):
        if all(_is_blank(row.get(column)) for column in TEE_COLUMNS):
            continue
        name = "" if _is_blank(row.get("Tee")) else str(row["Tee"]).strip()
        if not name:
            raise ValueError("Every tee row must have a tee name.")
        if name.casefold() in seen_names:
            raise ValueError(f"Tee names must be unique: {name}.")
        seen_names.add(name.casefold())

        slope = _positive_number(row.get("Slope"), f"Slope for {name}")
        rating = _positive_number(row.get("Rating"), f"Rating for {name}")
        par_value = _positive_number(row.get("Par"), f"Par for {name}")
        if not par_value.is_integer():
            raise ValueError(f"Par for {name} must be a whole number.")
        tees[name] = {
            "slope": slope,
            "rating": rating,
            "par": int(par_value),
        }
    if not tees:
        raise ValueError("Add at least one tee with its slope, rating and par.")
    return tees


def build_course_record(name, latitude, longitude, tee_rows, existing=None):
    name = "" if name is None else str(name).strip()
    if not name or len(name) > 160 or any(ord(char) < 32 for char in name):
        raise ValueError("Enter a course name between 1 and 160 characters.")

    latitude = _coordinate(latitude, "Latitude", -90, 90)
    longitude = _coordinate(longitude, "Longitude", -180, 180)
    if (latitude is None) != (longitude is None):
        raise ValueError("Provide both Latitude and Longitude, or leave both blank.")

    record = dict(existing) if isinstance(existing, dict) else {}
    record["tees"] = _course_tees(tee_rows)
    record["archived"] = bool(record.get("archived", False))
    if latitude is None:
        record.pop("latitude", None)
        record.pop("longitude", None)
    else:
        record["latitude"] = latitude
        record["longitude"] = longitude
    return name, record


def _tee_frame(course_info):
    tees = course_info.get("tees", {})
    return pd.DataFrame([
        {
            "Tee": tee_name,
            "Slope": tee.get("slope"),
            "Rating": tee.get("rating"),
            "Par": tee.get("par"),
        }
        for tee_name, tee in sorted(tees.items())
        if isinstance(tee, dict)
    ], columns=TEE_COLUMNS)


def _coordinate_text(course_info, key):
    value = course_info.get(key)
    return "" if value is None else str(value)


def _save_courses(courses, version):
    try:
        save_versioned("data/course_data.json", courses, sha=version)
    except ConcurrentUpdateError as exc:
        st.error(f"Course data changed in another session. Reload and retry. {exc}")
        return False
    return True


def _course_table(courses):
    rows = []
    for name, info in sorted(courses.items()):
        if not isinstance(info, dict):
            continue
        rows.append({
            "Course": name,
            "Status": "Archived" if info.get("archived") else "Active",
            "Tees": ", ".join(sorted(info.get("tees", {}))),
            "Latitude": info.get("latitude"),
            "Longitude": info.get("longitude"),
        })
    return pd.DataFrame(rows, columns=["Course", "Status", "Tees", "Latitude", "Longitude"])


def show_course_manager_page():
    st.title("Course Manager")
    courses, version = read_document("data/course_data.json")
    if courses is None:
        courses = {}
    if not isinstance(courses, dict):
        st.error("Course data has an unexpected format.")
        return

    st.caption(
        "Manage course locations and tee ratings. Archived courses are hidden from "
        "the map and handicap selectors; historical scores and pairings are retained."
    )
    action = st.radio(
        "Course action",
        ["Add course", "Edit course", "Archive course", "Restore course"],
        horizontal=True,
    )

    if action == "Add course":
        with st.form("add_course_form"):
            name = st.text_input("Course name")
            latitude = st.text_input("Latitude (optional)")
            longitude = st.text_input("Longitude (optional)")
            tee_rows = st.data_editor(
                pd.DataFrame(columns=TEE_COLUMNS),
                num_rows="dynamic",
                column_config={
                    "Tee": st.column_config.TextColumn("Tee"),
                    "Slope": st.column_config.NumberColumn("Slope", min_value=1),
                    "Rating": st.column_config.NumberColumn("Rating", min_value=1.0, step=0.1),
                    "Par": st.column_config.NumberColumn("Par", min_value=1, step=1),
                },
                hide_index=True,
                width="stretch",
                key="add_course_tees",
            )
            submitted = st.form_submit_button("Create course")
        if submitted:
            try:
                new_name, record = build_course_record(name, latitude, longitude, tee_rows)
                if any(existing.casefold() == new_name.casefold() for existing in courses):
                    raise ValueError(f"A course named {new_name} already exists.")
                updated = dict(courses)
                updated[new_name] = record
                if _save_courses(updated, version):
                    courses = updated
                    st.success(f"{new_name} was created.")
            except ValueError as exc:
                st.error(str(exc))

    elif action == "Edit course":
        names = sorted(courses)
        if not names:
            st.info("There are no courses to edit.")
        else:
            selected = st.selectbox("Course to edit", names, key="edit_course_selection")
            course_info = courses[selected]
            with st.form(f"edit_course_form_{selected}"):
                name = st.text_input("Course name", value=selected)
                latitude = st.text_input("Latitude (optional)", value=_coordinate_text(course_info, "latitude"))
                longitude = st.text_input("Longitude (optional)", value=_coordinate_text(course_info, "longitude"))
                tee_rows = st.data_editor(
                    _tee_frame(course_info),
                    num_rows="dynamic",
                    column_config={
                        "Tee": st.column_config.TextColumn("Tee"),
                        "Slope": st.column_config.NumberColumn("Slope", min_value=1),
                        "Rating": st.column_config.NumberColumn("Rating", min_value=1.0, step=0.1),
                        "Par": st.column_config.NumberColumn("Par", min_value=1, step=1),
                    },
                    hide_index=True,
                    width="stretch",
                    key=f"edit_course_tees_{selected}",
                )
                submitted = st.form_submit_button("Save course")
            if submitted:
                try:
                    new_name, record = build_course_record(
                        name, latitude, longitude, tee_rows, existing=course_info
                    )
                    if any(
                        other.casefold() == new_name.casefold() and other != selected
                        for other in courses
                    ):
                        raise ValueError(f"A course named {new_name} already exists.")
                    updated = dict(courses)
                    if new_name != selected:
                        del updated[selected]
                    updated[new_name] = record
                    if _save_courses(updated, version):
                        courses = updated
                        st.success(f"{new_name} was updated.")
                        if new_name != selected:
                            st.caption(
                                "Historical scores and pairings keep the course name "
                                "recorded when they were created."
                            )
                except ValueError as exc:
                    st.error(str(exc))

    elif action in ("Archive course", "Restore course"):
        archived = action == "Restore course"
        choices = sorted(
            name
            for name, info in courses.items()
            if isinstance(info, dict) and bool(info.get("archived")) == archived
        )
        if not choices:
            st.info("There are no courses available for this action.")
        else:
            selected = st.selectbox("Course", choices, key=f"{action}_selection")
            confirm = st.checkbox(
                "Confirm this change",
                key=f"{action}_confirm",
            )
            if st.button(action, disabled=not confirm, key=f"{action}_button"):
                updated = dict(courses)
                updated[selected] = dict(updated[selected])
                updated[selected]["archived"] = not archived
                if _save_courses(updated, version):
                    courses = updated
                    st.success(f"{selected} was {'restored' if archived else 'archived'}.")

    st.subheader("Courses")
    table = _course_table(courses)
    if table.empty:
        st.info("No courses are in the database yet.")
    else:
        st.dataframe(table, hide_index=True, width="stretch")
