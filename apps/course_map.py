import math
import re
from collections import Counter

import pandas as pd
import pydeck as pdk
import streamlit as st

from backend.goam_calculator import GOAMCalculator
from utils.json_utils import load_json
from utils.player_records import (
    ambiguous_player_names, find_account_player, name_key, player_name_map,
    player_names, player_nicknames,
)


def _course_key(name):
    canonical = GOAMCalculator._canonical_course_name(name)
    key = name_key(canonical)
    if key in {"pgc", "pretoria golf club"}:
        return "pretoria golf club"
    if key == "pretoria country club":
        return key
    key = re.sub(r"\s+(?:golf\s+(?:and\s+)?country\s+club|golf\s+club|country\s+club|cc|gc)$", "", key)
    return {"the els club - copperleaf": "copperleaf"}.get(key, key)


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


def _course_score_summaries(scores, players, player):
    rounds = GOAMCalculator.build_from_json(scores)
    if rounds.empty:
        return {}, 0
    aliases = player_name_map(players)
    player_key = name_key(player.get("name"))
    rounds = rounds[
        rounds["Name"].map(lambda name: name_key(aliases.get(name_key(name))) == player_key)
    ].copy()
    if rounds.empty:
        return {}, 0

    rounds["Course"] = rounds["Course"].map(_course_key)
    invalid_count = 0
    for column in ("Strokes", "IPS"):
        original = rounds[column]
        numeric = pd.to_numeric(original, errors="coerce")
        finite = numeric.map(math.isfinite)
        provided = original.notna() & original.map(lambda value: not isinstance(value, str) or bool(value.strip()))
        invalid_count += int((provided & ~finite).sum())
        rounds[column] = numeric.where(finite)

    summaries = {}
    for course, group in rounds.groupby("Course"):
        strokes = group["Strokes"].dropna()
        ips = group["IPS"].dropna()

        def display(value):
            return f"{value:g}" if pd.notna(value) else "N/A"

        def average(values):
            return f"{values.mean():.1f}" if not values.empty else "N/A"

        summaries[course] = (
            f"Best: {display(strokes.min())} strokes / {display(ips.max())} IPS\n"
            f"Worst: {display(strokes.max())} strokes / {display(ips.min())} IPS\n"
            f"Average: {average(strokes)} strokes / {average(ips)} IPS\n"
            "Strokes and IPS ranked separately."
        )
    return summaries, invalid_count


def show_course_map(user):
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

    summaries = {}
    no_scores = "Score statistics are unavailable."
    players = load_json("data/players.json")
    if not isinstance(players, list) or not all(isinstance(player, dict) for player in players):
        st.error("Player data is unavailable; course score statistics cannot be shown.")
    else:
        player = find_account_player(players, user)
        if player is None:
            st.warning("No unique player matches this account's name and HNA number.")
            no_scores = "Player account could not be linked."
        else:
            scores = load_json("data/goam_scores.json")
            if not isinstance(scores, dict):
                st.error("Score data is unavailable; course score statistics cannot be shown.")
            else:
                ambiguous = ambiguous_player_names(players)
                if any(name_key(name) in ambiguous for name in player_names(player) + player_nicknames(player)):
                    st.warning("Some player names are ambiguous; those recorded scores are not included.")
                summaries, invalid_count = _course_score_summaries(scores, players, player)
                if invalid_count:
                    st.warning("Some recorded score values are invalid and were excluded from course statistics.")
                no_scores = "No recorded scores at this course."

    course_keys = [_course_key(marker["course"]) for marker in markers]
    duplicate_keys = {key for key, count in Counter(course_keys).items() if count > 1}
    if duplicate_keys:
        st.warning("Some map course names are ambiguous; their score statistics cannot be linked.")
    for marker, course_key in zip(markers, course_keys):
        if course_key in duplicate_keys:
            marker["score_summary"] = "Course name is ambiguous."
        else:
            marker["score_summary"] = summaries.get(course_key, no_scores)

    st.caption("Hover for your recorded course statistics; select a marker for tee details.")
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
        tooltip={"text": "{course}\n{score_summary}"},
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
