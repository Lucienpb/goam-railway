#---------------------------------
# GOAM Scores & Rounds App (SPLIT VERSION)
#   - Leaderboards page
#   - Scorecards page
#---------------------------------

import io
import os
import streamlit as st
import pandas as pd
from PIL import Image, ImageDraw, ImageFont

from backend.goam_loader import GOAMLoader
from backend.goam_rounds import GOAMRounds
from backend.goam_calculator import GOAMCalculator
from utils.annual_caps import CAPS_START_YEAR, current_goam_year
from utils.player_records import (
    ambiguous_recorded_names, blocked_archived_players, player_name_map, resolve_player_name,
)
from utils.json_utils import load_json, save_json
from utils.storage import update_document


# ---------------------------------------------------------
# INTERNAL STATE
# ---------------------------------------------------------
def _get_rounds_state():
    if "goam_rounds" not in st.session_state:
        st.session_state.goam_rounds = GOAMRounds()
    return st.session_state.goam_rounds


def _format_pos_change(delta):
    if delta is None:
        return "–"
    try:
        d = int(delta)
    except (TypeError, ValueError):
        return "–"

    if d > 0:
        return f"⬆️ {d}"
    if d < 0:
        return f"⬇️ {abs(d)}"
    return "➡️"


def _to_int_or_none(value):
    try:
        if value is None:
            return None
        s = str(value).strip()
        if s == "":
            return None
        return int(float(s))
    except Exception:
        return None


def _is_blank(value):
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except Exception:
        pass
    return str(value).strip() == ""


def _load_font(size, bold=False):
    font_candidates = [
        "arialbd.ttf" if bold else "arial.ttf",
        "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf",
    ]

    for font_name in font_candidates:
        try:
            return ImageFont.truetype(font_name, size)
        except Exception:
            continue

    return ImageFont.load_default()


def _compute_nett(player):
    strokes = _to_int_or_none(player.get("strokes"))
    handicap = _to_int_or_none(player.get("handicap"))
    if strokes is None or handicap is None:
        return None
    return strokes - handicap


def _build_scoreboard_image(month_key, month_data, best_gross_override=None, best_nett_override=None):
    players = month_data.get("players", [])
    course_name = str(month_data.get("course", "")).strip() or "Unknown Course"
    title = f"GOAM at {course_name} — {month_key}"

    valid_players = [p for p in players if str(p.get("name", "")).strip()]
    sorted_players = sorted(valid_players, key=lambda p: (_to_int_or_none(p.get("ips")) or -9999), reverse=True)
    top3 = sorted_players[:3]
    full_field = [
        [
            str(p.get("name", "")).strip(),
            _to_int_or_none(p.get("strokes")) or "",
            _to_int_or_none(p.get("ips")) or "",
        ]
        for p in sorted_players
    ]

    best_gross_name = month_data.get("best_gross")
    best_gross_score = None
    if best_gross_name:
        best_gross_player = next((p for p in valid_players if p.get("name") == best_gross_name), None)
        if best_gross_player:
            best_gross_score = _to_int_or_none(best_gross_player.get("strokes"))

    if best_gross_override:
        override_name = str(best_gross_override.get("name", "")).strip()
        override_score = _to_int_or_none(best_gross_override.get("score"))
        if override_name:
            best_gross_name = override_name
        if override_score is not None:
            best_gross_score = override_score

    best_nett_name = month_data.get("best_nett")
    best_nett_score = None
    if best_nett_name:
        best_nett_player = next((p for p in valid_players if p.get("name") == best_nett_name), None)
        if best_nett_player:
            best_nett_score = _compute_nett(best_nett_player)

    if best_nett_override:
        override_name = str(best_nett_override.get("name", "")).strip()
        override_score = _to_int_or_none(best_nett_override.get("score"))
        if override_name:
            best_nett_name = override_name
        if override_score is not None:
            best_nett_score = override_score

    def award_lines(field_name):
        lines = []
        for player in sorted_players:
            value = player.get(field_name)
            if _is_blank(value):
                continue
            hole = _to_int_or_none(value)
            if hole is None:
                lines.append(str(player.get("name", "")))
            else:
                lines.append(f"{player.get('name', '')} (H{hole})")
        return ", ".join(lines) if lines else "-"

    def merge_awards(*keys):
        merged = []
        for key in keys:
            values = award_lines(key)
            if values == "-":
                continue
            merged.extend([v.strip() for v in values.split(",") if v.strip()])
        return ", ".join(merged) if merged else "-"

    np_line = f"NP: {merge_awards('np1', 'np2')}"
    ld_line = f"LD: {merge_awards('ld1', 'ld2')}"

    liv_totals = month_data.get("liv_totals") or {}
    if not liv_totals:
        grouped = {}
        for player in valid_players:
            team = str(player.get("team", "")).strip()
            ips = _to_int_or_none(player.get("ips"))
            if not team or ips is None:
                continue
            grouped.setdefault(team, []).append(ips)
        liv_totals = {team: sum(sorted(values, reverse=True)[:3]) for team, values in grouped.items()}

    pools = []
    for player in valid_players:
        pool_bet = player.get("pool_bet")
        if _is_blank(pool_bet):
            continue
        pools.append((str(player.get("name", "")), str(pool_bet)))

    fines_total = _to_int_or_none(month_data.get("fines_total"))
    if fines_total is None:
        fines_total = sum(_to_int_or_none(player.get("fines")) or 0 for player in valid_players)

    width, height = 1200, 1800
    img = Image.new("RGB", (width, height), (244, 225, 185))
    draw = ImageDraw.Draw(img)

    title_font = _load_font(56, bold=True)
    section_font = _load_font(42, bold=True)
    body_font = _load_font(34)
    body_bold_font = _load_font(35, bold=True)
    small_font = _load_font(30)

    # Parchment gradient + subtle texture.
    for y in range(height):
        shade = int(242 - (y / float(height)) * 26)
        draw.line([(0, y), (width, y)], fill=(shade, shade - 16, shade - 48))

    for y in range(40, height, 22):
        for x in range(30, width, 24):
            tone = 186 + ((x + y) % 18)
            draw.point((x, y), fill=(tone, tone - 18, tone - 40))

    red = (148, 17, 17)
    blue = (22, 52, 103)
    ink = (60, 39, 24)

    # Border and center guide.
    draw.rounded_rectangle((14, 14, width - 14, height - 14), radius=20, outline=(158, 103, 60), width=6)
    divider_x = 585
    draw.line((divider_x, 185, divider_x, height - 180), fill=(170, 116, 74), width=3)

    title_bbox = draw.textbbox((0, 0), title, font=title_font)
    title_w = title_bbox[2] - title_bbox[0]
    title_x = max(42, (width - title_w) // 2)
    draw.text((title_x, 58), title, fill=red, font=title_font)
    draw.line((95, 135, width - 95, 135), fill=red, width=4)

    # Decorative icon sketches to mimic the reference poster style.
    draw.ellipse((20, 255, 160, 325), fill=(98, 145, 54), outline=blue, width=3)
    draw.rectangle((98, 170, 104, 265), fill=ink)
    draw.polygon([(104, 174), (164, 194), (104, 220)], fill=(184, 30, 24), outline=ink)

    cart_x, cart_y = 820, 182
    draw.rectangle((cart_x, cart_y + 32, cart_x + 95, cart_y + 72), outline=blue, width=4)
    draw.rectangle((cart_x + 55, cart_y + 5, cart_x + 110, cart_y + 45), outline=blue, width=4)
    draw.ellipse((cart_x + 8, cart_y + 66, cart_x + 34, cart_y + 94), outline=blue, width=4)
    draw.ellipse((cart_x + 72, cart_y + 66, cart_x + 98, cart_y + 94), outline=blue, width=4)
    draw.ellipse((962, 198, 1025, 262), outline=blue, width=4)
    draw.rectangle((991, 262, 997, 286), fill=blue)

    draw.ellipse((1010, 760, 1085, 835), outline=blue, width=4)
    draw.polygon([(1047, 835), (1025, 878), (1068, 878)], fill=blue)

    draw.line((66, 1360, 96, 1540), fill=blue, width=6)
    draw.line((92, 1364, 136, 1536), fill=blue, width=6)
    draw.ellipse((52, 1344, 100, 1382), outline=blue, width=4)
    draw.ellipse((82, 1344, 132, 1382), outline=blue, width=4)

    draw.rectangle((1000, 1500, 1110, 1670), outline=blue, width=4)
    draw.rectangle((1110, 1540, 1136, 1652), outline=blue, width=4)
    draw.arc((1004, 1468, 1110, 1548), 180, 360, fill=blue, width=4)
    draw.ellipse((1010, 1464, 1118, 1540), fill=(236, 232, 222), outline=blue, width=2)

    def section_header(x, y, text):
        draw.text((x, y), text, fill=red, font=section_font)
        draw.line((x, y + 46, x + 300, y + 46), fill=(176, 112, 66), width=2)

    # Left column.
    section_header(96, 246, "TOP 3 (IPS):")
    y = 318
    for idx, player in enumerate(top3, 1):
        name = str(player.get("name", "")).strip()
        ips = _to_int_or_none(player.get("ips"))
        draw.text((112, y), f"{idx}. {name} {ips if ips is not None else ''}", fill=blue, font=body_bold_font)
        y += 46

    section_header(22, 470, "* BEST GROSS:")
    draw.text(
        (66, 530),
        f"{best_gross_name or '-'} {best_gross_score if best_gross_score is not None else ''}",
        fill=blue,
        font=body_bold_font,
    )

    section_header(22, 610, "* BEST NETT:")
    draw.text(
        (66, 670),
        f"{best_nett_name or '-'} {best_nett_score if best_nett_score is not None else ''}",
        fill=blue,
        font=body_bold_font,
    )

    section_header(22, 748, "* NP & LD:")
    draw.text((66, 807), np_line, fill=blue, font=small_font)
    draw.text((66, 852), ld_line, fill=blue, font=small_font)

    right_header_x = 595
    right_name_x = 600
    right_strokes_x = 905
    right_ips_x = 995

    section_header(right_header_x, 246, "FULL FIELD:")
    y = 318
    for name, strokes, ips in full_field:
        draw.text((right_name_x, y), str(name), fill=blue, font=body_font)
        draw.text((right_strokes_x, y), str(strokes), fill=ink, font=body_bold_font)
        draw.text((right_ips_x, y), str(ips), fill=blue, font=body_bold_font)
        y += 40

    section_header(22, 940, "* LIV TEAMS:")
    y = 1000
    ranked_teams = sorted(liv_totals.items(), key=lambda item: item[1], reverse=True)
    for team, total in ranked_teams:
        draw.text((66, y), f"{team} {total}", fill=blue, font=body_font)
        y += 42

    y = max(y + 22, 1668)
    draw.line((28, y - 14, width - 28, y - 14), fill=(176, 112, 66), width=2)
    pools_text = "  ".join(f"{name} {amount}" for name, amount in pools) if pools else "None"
    draw.text((30, y), f"POOLS: {pools_text}", fill=red, font=body_bold_font)
    draw.text((900, y), "FINES:", fill=red, font=body_bold_font)
    draw.text((905, y + 42), f"R{fines_total} Each", fill=blue, font=body_bold_font)

    image_buffer = io.BytesIO()
    img.save(image_buffer, format="PNG")
    image_buffer.seek(0)
    return image_buffer.getvalue()


def _generated_scorecard_to_rows():
    generated_scorecard = load_json("data/generated_scorecard.json")
    if not isinstance(generated_scorecard, dict):
        return pd.DataFrame(), "Generated scorecard file missing or invalid."

    month_key = str(generated_scorecard.get("month_key", "")).strip()
    course_name = str(generated_scorecard.get("course", "")).strip()
    rows = generated_scorecard.get("scorecard", [])

    if not rows:
        return pd.DataFrame(), "No generated scorecard rows found."
    if not month_key:
        return pd.DataFrame(), "Generated scorecard is missing month_key."
    if not course_name:
        return pd.DataFrame(), "Generated scorecard is missing course name."

    out = []
    for idx, row in enumerate(rows, 1):
        name = str(row.get("Name", "")).strip()
        if not name:
            continue

        strokes = _to_int_or_none(row.get("Strokes"))
        ips = _to_int_or_none(row.get("IPS"))
        if strokes is None or ips is None:
            continue

        out.append(
            {
                "Name": name,
                "Strokes": strokes,
                "IPS": ips,
                "Course": course_name,
                "Month": month_key,
                "Team": str(row.get("LIV", "")).strip(),
            }
        )

    if not out:
        return pd.DataFrame(), "Generated scorecard has no valid rows with numeric Strokes and IPS."

    return pd.DataFrame(out), None


def _build_direct_round_players(records):
    players = []
    invalid_rows = []
    seen_names = set()

    for idx, row in enumerate(records, 1):
        name = str(row.get("Name", "")).strip()
        if not name:
            continue

        if name.lower() in seen_names:
            invalid_rows.append((idx, f"Duplicate player name: {name}"))
            continue
        seen_names.add(name.lower())

        strokes = _to_int_or_none(row.get("Strokes"))
        ips = _to_int_or_none(row.get("IPS"))
        if strokes is None or ips is None:
            invalid_rows.append((idx, f"Strokes and IPS are required for {name}"))
            continue
        if strokes < 18 or strokes > 300:
            invalid_rows.append((idx, f"Strokes for {name} must be between 18 and 300"))
            continue
        if ips < 0 or ips > 72:
            invalid_rows.append((idx, f"IPS for {name} must be between 0 and 72"))
            continue

        player = {
            "name": name,
            "strokes": strokes,
            "ips": ips,
            "team": str(row.get("LIV", "")).strip(),
        }
        handicap = _to_int_or_none(row.get("Handicap"))
        if handicap is not None:
            player["handicap"] = handicap
            player["nett"] = strokes - handicap
        players.append(player)

    return players, invalid_rows


def _to_float_or_none(value):
    try:
        if value is None:
            return None
        if pd.isna(value):
            return None
        s = str(value).strip()
        if s == "":
            return None
        return float(s)
    except Exception:
        return None


def _excluded_score_text(value):
    return (
        f"<i>{value}</i> "
        "<span style='color:#e53935;font-weight:700;'>X</span>"
    )


def _render_html_table(df):
    table_html = df.to_html(index=False, escape=False)
    st.markdown(
        """
        <style>
        .goam-table table { width: 100%; border-collapse: collapse; }
        .goam-table th, .goam-table td { text-align: left; padding: 6px 8px; }
        .goam-table thead th { border-bottom: 1px solid rgba(250,250,250,0.20); }
        </style>
        """,
        unsafe_allow_html=True,
    )
    st.markdown(f'<div class="goam-table">{table_html}</div>', unsafe_allow_html=True)


def _format_score_columns_no_decimals(table_df, score_cols, one_decimal_cols=None):
    out = table_df.copy()
    one_decimal_cols = set(one_decimal_cols or [])

    for col in score_cols:
        if col not in out.columns:
            continue

        def _format_cell(value):
            if _is_blank(value):
                return ""

            if col in one_decimal_cols:
                as_float = _to_float_or_none(value)
                if as_float is not None:
                    return round(as_float, 1)

            as_int = _to_int_or_none(value)
            if as_int is not None:
                return as_int
            return value

        out[col] = out[col].apply(_format_cell)

    return out


def _apply_dropped_score_italic(table_df, course_cols, games_col, score_kind):
    if table_df.empty:
        return table_df

    out = table_df.copy()
    # We write formatted strings into per-course cells, so ensure these
    # columns are object dtype first to avoid pandas incompatible-dtype warnings.
    for col in course_cols:
        if col in out.columns:
            out[col] = out[col].astype("object")

    for idx, row in table_df.iterrows():
        games_played = _to_int_or_none(row.get(games_col))
        if games_played is None or games_played <= 6:
            continue

        scored_cells = []
        for col in course_cols:
            score = _to_float_or_none(row.get(col))
            if score is None:
                continue
            scored_cells.append((col, score))

        if len(scored_cells) <= 6:
            continue

        dropped_count = min(games_played - 6, len(scored_cells) - 6)
        if dropped_count <= 0:
            continue

        # IPS: drop lowest rounds. Strokes-over-par: drop highest rounds.
        drop_highest = score_kind == "strokes"
        scored_cells = sorted(scored_cells, key=lambda x: x[1], reverse=drop_highest)

        for col, _ in scored_cells[:dropped_count]:
            out.at[idx, col] = _excluded_score_text(out.at[idx, col])

    return out


# ---------------------------------------------------------
# LOAD + PREPARE DATA (shared by both pages)
# ---------------------------------------------------------
def _linked_score_names(frame, players):
    names = player_name_map(players)
    result = frame.copy()
    result["Name"] = result["Name"].map(lambda value: resolve_player_name(value, names))
    return result


def _warn_ambiguous_score_names(frame, players):
    names = ambiguous_recorded_names(frame["Name"], players)
    if names:
        st.warning("Some recorded score names are ambiguous and cannot be linked automatically: " + ", ".join(names))


def _blocked_archived_scores(records, players, scores, month_key):
    previous_round = scores.get(month_key, {}) if isinstance(scores, dict) else {}
    previous_players = previous_round.get("players", []) if isinstance(previous_round, dict) else []
    recorded = [
        player.get("name", "")
        for player in previous_players if isinstance(player, dict)
    ]
    return blocked_archived_players(
        [player["name"] for player in records], players, recorded,
        GOAMCalculator._month_sort_value(month_key),
    )


def _load_scores(link_names=False):
    rounds = _get_rounds_state()

    try:
        goam_scores = GOAMLoader.load_json_scores("data/goam_scores.json")
        season_rounds = GOAMCalculator.build_from_json(goam_scores)
        if season_rounds.empty:
            return None, None, "No GOAM scores found. Load data via Data Manager."
        if link_names:
            players = load_json("data/players.json")
            if not isinstance(players, list):
                raise ValueError("Player data is unavailable; names cannot be linked.")
            _warn_ambiguous_score_names(season_rounds, players)
            season_rounds = _linked_score_names(season_rounds, players)
        # --- ADD ROUND NUMBERS ---
        season_rounds = season_rounds.sort_values(["Course"]).reset_index(drop=True)
        season_rounds["Round"] = season_rounds.groupby(["Course"]).ngroup() + 1


        if not season_rounds.empty:
            # Reset stored rounds
            rounds.rounds = []
            
            for rnd in sorted(season_rounds["Round"].unique()):
                df_round = season_rounds[season_rounds["Round"] == rnd]
                leaderboard = GOAMCalculator.build_ips_leaderboard(df_round)
                rounds.update_position_history(leaderboard)
                rounds.rounds.append(df_round)
        else:
            return None, None, "No GOAM scores found. Load data via Data Manager."

    except Exception as e:
        return None, None, f"Error loading GOAM scores: {e}"

    all_rounds_df = rounds.get_all_rounds()
    if all_rounds_df.empty:
        return None, None, "No rounds available."

    return rounds, all_rounds_df, None


# ---------------------------------------------------------
# PAGE 1 — LEADERBOARDS
# ---------------------------------------------------------
def show_leaderboards():
    st.header("📘 GOAM Scores & Rounds — Leaderboards")

    rounds, all_rounds_df, error = _load_scores(link_names=True)
 
    if error:
        st.error(error)
        return

    include_generated = st.checkbox(
        "Include generated scorecard (without publishing)",
        value=False,
        help="Temporarily adds data/generated_scorecard.json to leaderboard calculations.",
    )

    if include_generated:
        generated_df, generated_error = _generated_scorecard_to_rows()
        if generated_error:
            st.warning(generated_error)
        elif not generated_df.empty:
            players = load_json("data/players.json")
            if not isinstance(players, list):
                st.error("Player data is unavailable; names cannot be linked.")
                return
            blocked = _blocked_archived_scores(
                [{"name": name} for name in generated_df["Name"]],
                players, load_json("data/goam_scores.json"), generated_df["Month"].iloc[0],
            )
            if blocked:
                st.error(f"Archived players cannot be added to a new round: {', '.join(blocked)}.")
                return
            _warn_ambiguous_score_names(generated_df, players)
            generated_df = _linked_score_names(generated_df, players)
            all_rounds_df = pd.concat([all_rounds_df, generated_df], ignore_index=True)
            st.caption(
                f"Included generated scorecard: {generated_df['Course'].iloc[0]} "
                f"({generated_df['Month'].iloc[0]}) with {len(generated_df)} players."
            )

    # Course selection
    st.subheader("🎯 Select courses to include in leaderboards")

    all_courses = GOAMCalculator.list_courses(all_rounds_df)
    active_courses = GOAMCalculator.get_active_courses(all_rounds_df)

    selected_courses = st.multiselect(
        "Only include these courses:",
        all_courses,
        default=active_courses
    )

    filtered_df = all_rounds_df[all_rounds_df["Course"].isin(selected_courses)]

    # Leaderboard calculations
    ips_table = GOAMCalculator.build_ips_leaderboard(filtered_df)
    strokes_table = GOAMCalculator.build_strokes_leaderboard(filtered_df)
    liv_table = GOAMCalculator.build_liv_leaderboard(filtered_df)

    if ips_table.empty:
        st.info("No IPS data available for selected courses.")
        return

    ips_table.rename(columns={c: c.strip() for c in ips_table.columns}, inplace=True)

    if "Position" not in ips_table.columns:
        if "IPS" in ips_table.columns:
            ips_table["Position"] = (
                ips_table["IPS"]
                .rank(ascending=False, method="min")
                .astype(int)
            )
        else:
            st.error("IPS column missing from IPS leaderboard.")
            return

    # 🔥 HERE: calculate position change inside GOAMRounds
    rounds.update_position_history(ips_table)

    ips_table = ips_table.copy()

    # Position Movement column
    movement = GOAMCalculator.calculate_position_movement(filtered_df)
    if movement and "Name" in ips_table.columns:
        ips_table.insert(2, "Pos. Mov.", ips_table["Name"].map(movement).fillna("–"))

    # Drop internal Position column before display
    display_table = ips_table.drop(columns=["Position"])

    # Leaderboard selector
    st.subheader("🏆 Leaderboards")

    leaderboard_choice = st.selectbox(
        "Select leaderboard:",
        ["IPS", "Strokes", "LIV"],
        index=0
    )

    if leaderboard_choice == "IPS":
        st.subheader("🏆 IPS Leaderboard (Best 6 + Course Breakdown)")
        ips_course_cols = [c for c in selected_courses if c in display_table.columns]
        ips_display = _format_score_columns_no_decimals(
            display_table,
            score_cols=["Pos", "IPS", "Best6_IPS", "Avg_IPS", "Rounds_Played"] + ips_course_cols,
            one_decimal_cols=["Avg_IPS"],
        )
        ips_display = _apply_dropped_score_italic(
            ips_display,
            course_cols=ips_course_cols,
            games_col="Rounds_Played",
            score_kind="ips",
        )
        _render_html_table(ips_display)
        st.caption("For players with more than 6 games, dropped IPS rounds are shown in italics with a red X.")
    elif leaderboard_choice == "Strokes":
        st.subheader("⛳ Strokes Leaderboard (Best 6 Over Par)")
        strokes_course_cols = [c for c in selected_courses if c in strokes_table.columns]
        strokes_display = _format_score_columns_no_decimals(
            strokes_table,
            score_cols=["Rank", "Best6_Strokes_Over_Par", "Games_Played"] + strokes_course_cols,
        )
        strokes_display = _apply_dropped_score_italic(
            strokes_display,
            course_cols=strokes_course_cols,
            games_col="Games_Played",
            score_kind="strokes",
        )
        _render_html_table(strokes_display)
        st.caption("For players with more than 6 games, dropped Strokes rounds are shown in italics with a red X.")
    elif leaderboard_choice == "LIV":
        st.subheader("🏁 LIV Team Leaderboard (Top 3 IPS per Course)")
        st.dataframe(liv_table, hide_index=True, use_container_width=True)


def show_scoreboard_poster():
    st.header("🖼️ GOAM Poster Scoreboard")

    goam_scores = load_json("data/goam_scores.json")
    if not isinstance(goam_scores, dict) or not goam_scores:
        st.info("No GOAM scores found to generate a poster.")
        return

    month_options = list(goam_scores.keys())
    scoreboard_month = st.selectbox(
        "Select month for poster image",
        ["None"] + month_options,
        key="poster_month_select",
    )

    if scoreboard_month != "None" and scoreboard_month in goam_scores:
        scoreboard_data = goam_scores[scoreboard_month]
        best_gross_override_name = st.text_input(
            "Best gross override name",
            value=str(scoreboard_data.get("best_gross") or ""),
            key="poster_best_gross_name",
        )
        default_best_gross_score = ""
        best_gross_player = next(
            (p for p in scoreboard_data.get("players", []) if p.get("name") == scoreboard_data.get("best_gross")),
            None,
        )
        if best_gross_player and best_gross_player.get("strokes") is not None:
            default_best_gross_score = str(int(float(best_gross_player.get("strokes"))))
        best_gross_override_score = st.text_input(
            "Best gross override score",
            value=default_best_gross_score,
            key="poster_best_gross_score",
        )

        best_nett_override_name = st.text_input(
            "Best nett override name",
            value=str(scoreboard_data.get("best_nett") or ""),
            key="poster_best_nett_name",
        )
        default_best_nett_score = ""
        best_nett_player = next(
            (p for p in scoreboard_data.get("players", []) if p.get("name") == scoreboard_data.get("best_nett")),
            None,
        )
        computed_nett = _compute_nett(best_nett_player or {})
        if computed_nett is not None:
            default_best_nett_score = str(computed_nett)
        best_nett_override_score = st.text_input(
            "Best nett override score",
            value=default_best_nett_score,
            key="poster_best_nett_score",
        )

        if st.button("Generate Poster Scoreboard"):
            image_bytes = _build_scoreboard_image(
                scoreboard_month,
                scoreboard_data,
                best_gross_override={
                    "name": best_gross_override_name,
                    "score": best_gross_override_score,
                },
                best_nett_override={
                    "name": best_nett_override_name,
                    "score": best_nett_override_score,
                },
            )
            st.session_state["poster_image_bytes"] = image_bytes
            filename_month = scoreboard_month.replace("'", "").replace(" ", "_")
            st.session_state["poster_image_filename"] = f"GOAM_{filename_month}_Poster.png"

    image_bytes = st.session_state.get("poster_image_bytes")
    if image_bytes:
        st.image(image_bytes, use_container_width=True)
        st.download_button(
            label="Download poster image",
            data=image_bytes,
            file_name=st.session_state.get("poster_image_filename", "goam_poster.png"),
            mime="image/png",
            use_container_width=True,
        )


# ---------------------------------------------------------
# PAGE 2 — SCORECARDS
# ---------------------------------------------------------
def show_scorecards():
    st.header("📂 GOAM Scorecards")

    goam_scores = load_json("data/goam_scores.json")
    rounds, all_rounds_df, error = _load_scores()
    if error:
        st.info(error)
        all_rounds_df = pd.DataFrame(columns=["Name", "Course", "Strokes", "IPS", "Team", "Month"])

    # Build course sheets
    course_sheets = GOAMCalculator.split_by_course(all_rounds_df)

    st.subheader("📄 View Score Cards")

    options = ["None"] + list(course_sheets.keys())
    choice = st.selectbox("Select Course", options)

    if choice in course_sheets:
        st.dataframe(course_sheets[choice], hide_index=True, use_container_width=True)

    st.subheader("✍️ Enter a Round")

    course_data = load_json("data/course_data.json")
    courses = sorted(course_data.keys()) if isinstance(course_data, dict) else []
    players_data = load_json("data/players.json")
    players_available = isinstance(players_data, list) and all(
        isinstance(player, dict) for player in players_data
    )
    if not players_available:
        st.error("Player data is unavailable; rounds cannot be published.")
    player_rows = []
    if players_available:
        for player in players_data:
            if player.get("archived"):
                continue
            name = str(player.get("name", "")).strip()
            if name:
                player_rows.append({
                    "Name": name,
                    "Strokes": None,
                    "IPS": None,
                    "LIV": str(player.get("team", "")).strip(),
                    "Handicap": (
                        None if current_goam_year() >= CAPS_START_YEAR
                        else _to_int_or_none(player.get("handicap_index"))
                    ),
                })

    direct_month = st.text_input(
        "Month key",
        value="",
        key="direct_round_month",
        help="Example: Jan'26",
    )
    direct_course = st.selectbox(
        "Course",
        options=courses,
        index=0 if courses else None,
        key="direct_round_course",
    )

    direct_df = pd.DataFrame(
        player_rows,
        columns=["Name", "Strokes", "IPS", "LIV", "Handicap"],
    )
    if current_goam_year() >= CAPS_START_YEAR:
        st.caption("Enter each player's calculated course handicap; an index cap is not a course handicap.")
    direct_editor = st.data_editor(
        direct_df,
        hide_index=True,
        use_container_width=True,
        num_rows="dynamic",
        column_config={
            "Strokes": st.column_config.NumberColumn(
                "Strokes", min_value=18, max_value=300, step=1
            ),
            "IPS": st.column_config.NumberColumn(
                "IPS", min_value=0, max_value=72, step=1
            ),
            "Handicap": st.column_config.NumberColumn(
                "Handicap", min_value=-36, max_value=54, step=1
            ),
        },
        key="direct_round_editor",
    )

    if st.button("Publish entered round", key="publish_direct_round"):
        month_key = direct_month.strip()
        course_name = str(direct_course).strip() if direct_course is not None else ""
        if not month_key:
            st.error("Month key is required.")
        elif not course_name:
            st.error("Course is required.")
        else:
            records = direct_editor.fillna("").to_dict(orient="records")
            players, invalid_rows = _build_direct_round_players(records)
            blocked = _blocked_archived_scores(players, players_data, goam_scores, month_key) if players_available else []
            if not players_available:
                st.error("Player data is unavailable; the round was not published.")
            elif invalid_rows:
                for _, message in invalid_rows:
                    st.error(message)
            elif blocked:
                st.error(f"Archived players cannot be added to a new round: {', '.join(blocked)}.")
            elif not players:
                st.error("Enter at least one player score.")
            else:
                existing_scores = goam_scores if isinstance(goam_scores, dict) else {}
                if month_key in existing_scores:
                    st.warning(
                        f"{month_key} already exists and will be overwritten."
                    )

                def publish(scores):
                    if not isinstance(scores, dict):
                        raise ValueError("Stored GOAM scores are invalid.")
                    scores[month_key] = {
                        "course": course_name,
                        "players": players,
                    }
                    return scores

                update_document("data/goam_scores.json", publish, {})
                st.success(f"Published entered round under {month_key}.")
                st.rerun()

    st.subheader("🧾 Scorecard from 4-Ball Generator")
    generated_scorecard = load_json("data/generated_scorecard.json")

    if isinstance(generated_scorecard, dict):
        generated_rows = generated_scorecard.get("scorecard", [])
        generated_month_key = str(generated_scorecard.get("month_key", "")).strip()
        generated_course_name = str(generated_scorecard.get("course", "")).strip()
    else:
        generated_rows = []
        generated_month_key = ""
        generated_course_name = ""

    if generated_rows:
        generated_df = pd.DataFrame(generated_rows)

        month_key = st.text_input(
            "Month key for this generated scorecard",
            value=generated_month_key,
            key="generated_scorecard_month_key",
            help="Example: Jul'26",
        )
        course_name = st.text_input(
            "Course name for this generated scorecard",
            value=generated_course_name,
            key="generated_scorecard_course_name",
        )

        edited_generated_df = st.data_editor(
            generated_df,
            hide_index=True,
            use_container_width=True,
            num_rows="fixed",
            disabled=["Fourball"],
            key="generated_scorecard_editor",
        )

        generated_df = edited_generated_df

        if st.button("Save generated scorecard edits"):
            cleaned_rows = edited_generated_df.fillna("").to_dict(orient="records")
            if not players_available:
                st.error("Player data is unavailable; the scorecard was not saved.")
            else:
                scorecard_players = [
                    {"name": str(row.get("Name") or "").strip()}
                    for row in cleaned_rows if str(row.get("Name") or "").strip()
                ]
                blocked = _blocked_archived_scores(
                    scorecard_players, players_data, goam_scores, month_key.strip()
                )
                if blocked:
                    st.error(f"Archived players cannot be added to a new round: {', '.join(blocked)}.")
                else:
                    save_json(
                        "data/generated_scorecard.json",
                        {
                            "month_key": month_key,
                            "course": course_name,
                            "scorecard": cleaned_rows,
                        },
                    )
                    st.success("Generated scorecard updated.")

        if st.button("Publish generated scorecard to GOAM scores"):
            month_key_clean = month_key.strip()
            course_name_clean = course_name.strip()

            if not month_key_clean:
                st.error("Month key is required before publishing.")
            elif not course_name_clean:
                st.error("Course name is required before publishing.")
            else:
                records = edited_generated_df.fillna("").to_dict(orient="records")
                invalid_rows = []
                players = []

                optional_map = {
                    "Handicap": "handicap",
                    "NP1": "np1",
                    "NP2": "np2",
                    "LD1": "ld1",
                    "LD2": "ld2",
                    "BG": "bg",
                    "BN": "bn",
                    "Pool Bet": "pool_bet",
                    "Pool Payouts": "pool_payouts",
                    "Fines": "fines",
                }

                for idx, row in enumerate(records, 1):
                    name = str(row.get("Name", "")).strip()
                    if not name:
                        continue

                    strokes = _to_int_or_none(row.get("Strokes"))
                    ips = _to_int_or_none(row.get("IPS"))

                    if strokes is None or ips is None:
                        invalid_rows.append(idx)
                        continue

                    player = {
                        "name": name,
                        "strokes": strokes,
                        "ips": ips,
                        "team": str(row.get("LIV", "")).strip(),
                    }

                    for source_col, target_key in optional_map.items():
                        value = _to_int_or_none(row.get(source_col))
                        if value is not None:
                            player[target_key] = value

                    players.append(player)

                blocked = _blocked_archived_scores(players, players_data, goam_scores, month_key_clean) if players_available else []
                if not players_available:
                    st.error("Player data is unavailable; the round was not published.")
                elif invalid_rows:
                    st.error(
                        "Strokes and IPS must be numeric for all players before publish. "
                        f"Invalid rows: {invalid_rows}"
                    )
                elif not players:
                    st.error("No valid player rows found to publish.")
                elif blocked:
                    st.error(f"Archived players cannot be added to a new round: {', '.join(blocked)}.")
                else:
                    def publish(scores):
                        if not isinstance(scores, dict):
                            raise ValueError("Stored GOAM scores are invalid.")
                        scores[month_key_clean] = {
                            "course": course_name_clean,
                            "players": players,
                        }
                        return scores

                    update_document("data/goam_scores.json", publish, {})
                    save_json(
                        "data/generated_scorecard.json",
                        {
                            "month_key": month_key_clean,
                            "course": course_name_clean,
                            "scorecard": records,
                        },
                    )
                    st.success(
                        f"Published generated scorecard under {month_key_clean}."
                    )
                    st.rerun()
    else:
        st.info("No generated scorecard found yet. Create one in 4-Ball Generation first.")

    include_generated_export = st.checkbox(
        "Include generated scorecard in workbook export (without publishing)",
        value=False,
        help="When enabled, export calculations include data/generated_scorecard.json.",
        key="include_generated_export_toggle",
    )

    export_df = all_rounds_df.copy()
    generated_export_df = pd.DataFrame()

    if include_generated_export:
        generated_export_df, generated_export_error = _generated_scorecard_to_rows()
        if generated_export_error:
            st.warning(generated_export_error)
        elif not generated_export_df.empty:
            if not players_available:
                st.error("Player data is unavailable; the generated scorecard cannot be included.")
            else:
                blocked = _blocked_archived_scores(
                    [{"name": name} for name in generated_export_df["Name"]],
                    players_data, goam_scores, generated_export_df["Month"].iloc[0],
                )
                if blocked:
                    st.error(f"Archived players cannot be added to a new round: {', '.join(blocked)}.")
                else:
                    export_df = pd.concat([export_df, generated_export_df], ignore_index=True)
                    st.caption(
                        f"Workbook export includes generated scorecard: {generated_export_df['Course'].iloc[0]} "
                        f"({generated_export_df['Month'].iloc[0]}) with {len(generated_export_df)} players."
                    )

    # Export workbook
    st.subheader("💾 Export updated GOAM workbook")

    if not players_available:
        st.warning("Workbook export is unavailable until player data is restored.")
        return
    _warn_ambiguous_score_names(export_df, players_data)
    linked_export_df = _linked_score_names(export_df, players_data)
    ips_table = GOAMCalculator.build_ips_leaderboard(linked_export_df)
    strokes_table = GOAMCalculator.build_strokes_leaderboard(linked_export_df)
    liv_table = GOAMCalculator.build_liv_leaderboard(linked_export_df)

    export_course_sheets = GOAMCalculator.split_by_course(export_df)

    output_file = GOAMCalculator.generate_output_filename()
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
        ips_table.to_excel(writer, sheet_name="IPS", index=False)
        strokes_table.to_excel(writer, sheet_name="Strokes", index=False)
        liv_table.to_excel(writer, sheet_name="LIV", index=False)

        if generated_rows:
            generated_df.to_excel(writer, sheet_name="GeneratedScorecard", index=False)

        for course, df in export_course_sheets.items():
            df.to_excel(writer, sheet_name=course, index=False)

    st.download_button(
        label=f"Download {output_file}",
        data=output.getvalue(),
        file_name=output_file,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )


# ---------------------------------------------------------
# MAIN ENTRY POINT
# ---------------------------------------------------------
def run_scores_app(mode="leaderboards"):
    if mode == "leaderboards":
        show_leaderboards()

    elif mode == "scorecards":
        show_scorecards()

    elif mode == "scoreboard_poster":
        show_scoreboard_poster()

    else:
        st.error("Invalid mode for run_scores_app()")
