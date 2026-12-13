import math

import pydeck as pdk
import streamlit as st

from utils.json_utils import load_json


def _is_missing_coordinate(value):
    return value is None or (isinstance(value, str) and not value.strip())


def _parse_coordinate(value, minimum, maximum):
    if isinstance(value, bool):
        return None
    try:
        coordinate = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(coordinate) or not minimum <= coordinate <= maximum:
        return None
    return coordinate


def build_course_markers(course_data):
    markers = []
    missing_count = 0
    invalid_count = 0
    for course, info in course_data.items():
        if not isinstance(info, dict):
            invalid_count += 1
            continue
        if info.get("archived"):
            continue
        latitude_value = info.get("latitude")
        longitude_value = info.get("longitude")
        if _is_missing_coordinate(latitude_value) and _is_missing_coordinate(longitude_value):
            missing_count += 1
            continue
        latitude = _parse_coordinate(latitude_value, -90, 90)
        longitude = _parse_coordinate(longitude_value, -180, 180)
        if latitude is None or longitude is None:
            invalid_count += 1
            continue
        markers.append({
            "course": course,
            "latitude": latitude,
            "longitude": longitude,
        })
    return markers, missing_count, invalid_count


def _course_tees(course_info):
    tees = course_info.get("tees", {})
    return [
        {
            "Tee": tee_name,
            "Slope": tee.get("slope"),
            "Rating": tee.get("rating"),
            "Par": tee.get("par"),
        }
        for tee_name, tee in sorted(tees.items())
        if isinstance(tee, dict)
    ]


def show_course_map():
    st.title("Golf Course Map")
    course_data = load_json("data/course_data.json")
    if not isinstance(course_data, dict):
        st.error("Course data has an unexpected format.")
        return
    if not course_data:
        st.info("No course data is available yet.")
        return

    markers, missing_count, invalid_count = build_course_markers(course_data)
    if missing_count:
        st.caption(
            f"{missing_count} course(s) have no coordinates and are not shown. "
            "Admins can add Latitude and Longitude columns to Course_Information.xlsx."
        )
    if invalid_count:
        st.warning(
            f"{invalid_count} course location(s) have invalid coordinates and are not shown."
        )
    if not markers:
        st.info("Add valid latitude and longitude values to display course markers.")
        return

    st.caption("Select a marker to view the course's tee details.")
    latitude = sum(marker["latitude"] for marker in markers) / len(markers)
    longitude = sum(marker["longitude"] for marker in markers) / len(markers)
    span = max(
        max(marker["latitude"] for marker in markers)
        - min(marker["latitude"] for marker in markers),
        max(marker["longitude"] for marker in markers)
        - min(marker["longitude"] for marker in markers),
    )
    zoom = 13 if span == 0 else max(3, min(12, math.log2(360 / span) - 1.5))
    chart = pdk.Deck(
        layers=[
            pdk.Layer(
                "ScatterplotLayer",
                id="course-markers",
                data=markers,
                get_position="[longitude, latitude]",
                get_radius=350,
                radius_min_pixels=7,
                radius_max_pixels=15,
                get_fill_color=[11, 61, 145, 220],
                get_line_color=[255, 255, 255],
                line_width_min_pixels=1,
                pickable=True,
                auto_highlight=True,
            )
        ],
        initial_view_state=pdk.ViewState(
            latitude=latitude,
            longitude=longitude,
            zoom=zoom,
        ),
        tooltip={"text": "{course}"},
    )
    selection = st.pydeck_chart(
        chart,
        height=550,
        key="course-map",
        on_select="rerun",
        selection_mode="single-object",
    )
    selected = selection.get("selection", {}).get("objects", {}).get("course-markers", [])
    if selected:
        course = selected[0].get("course")
        course_info = course_data.get(course)
        if isinstance(course_info, dict):
            st.subheader(course)
            tees = _course_tees(course_info)
            if tees:
                st.dataframe(tees, hide_index=True, width="stretch")
            else:
                st.info("No tee details are available for this course.")
