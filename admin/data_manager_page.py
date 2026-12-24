#######################################
# Data Manager Page (Admin Only)
#######################################

import streamlit as st
import pandas as pd
from collections import Counter
from datetime import datetime
import math

from utils.storage import read_document, save_versioned
from backend.goam_calculator import GOAMCalculator
from utils.player_records import blocked_archived_players, merge_player_record, validate_player_record
from utils.spreadsheet_utils import read_uploaded_sheets, read_uploaded_table

# -------------------------------------------------------------------
# SAFE HELPERS
# -------------------------------------------------------------------
def safe_str(value):
    if value is None:
        return ""
    if isinstance(value, float) and pd.isna(value):
        return ""
    return str(value).strip()


def safe_float(value, default=0.0):
    try:
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return default
        s = str(value).strip()
        if s == "":
            return default
        return float(s)
    except Exception:
        return default


def safe_int(value, default=0):
    try:
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return default
        s = str(value).strip()
        if s == "":
            return default
        return int(float(s))
    except Exception:
        return default


def _source_fields(row):
    fields = {}
    for column, value in row.items():
        column_name = str(column)
        if any(secret in column_name.lower() for secret in ("password", "secret", "token", "credential")):
            continue
        if pd.isna(value):
            fields[column_name] = None
        elif isinstance(value, datetime):
            fields[column_name] = value.isoformat()
        elif hasattr(value, "item"):
            value = value.item()
            fields[column_name] = None if isinstance(value, float) and not math.isfinite(value) else value
        elif isinstance(value, float) and not math.isfinite(value):
            fields[column_name] = None
        else:
            fields[column_name] = value
    return fields


def _course_coordinate(row, column, course, minimum, maximum):
    value = safe_str(row.get(column))
    if not value:
        return None
    try:
        coordinate = float(value)
    except ValueError as exc:
        raise ValueError(f"{column} for {course} must be a number.") from exc
    if not math.isfinite(coordinate) or not minimum <= coordinate <= maximum:
        raise ValueError(
            f"{column} for {course} must be between {minimum} and {maximum}."
        )
    return coordinate


# -------------------------------------------------------------------
# COURSES SECTION
# -------------------------------------------------------------------
def convert_course_excel_to_json(df: pd.DataFrame):
    required_cols = ["Course Name", "Tee Name", "Slope Rating", "Course Rating", "Par"]
    missing = [c for c in required_cols if c not in df.columns]
    if missing:
        raise ValueError(f"Missing required columns in Course_Information.xlsx: {missing}")

    courses = {}

    for _, row in df.iterrows():
        course = safe_str(row.get("Course Name"))
        tee = safe_str(row.get("Tee Name"))

        if not course or not tee:
            continue

        latitude = _course_coordinate(row, "Latitude", course, -90, 90)
        longitude = _course_coordinate(row, "Longitude", course, -180, 180)
        if (latitude is None) != (longitude is None):
            raise ValueError(f"Provide both Latitude and Longitude for {course}.")

        slope = safe_float(row.get("Slope Rating"))
        rating = safe_float(row.get("Course Rating"))
        par = safe_int(row.get("Par"))

        if course not in courses:
            courses[course] = {"tees": {}}
        if latitude is not None:
            existing_location = (
                courses[course].get("latitude"),
                courses[course].get("longitude"),
            )
            if existing_location[0] is not None and existing_location != (
                latitude,
                longitude,
            ):
                raise ValueError(
                    f"Latitude and Longitude must match across all tee rows for {course}."
                )
            courses[course]["latitude"] = latitude
            courses[course]["longitude"] = longitude

        tee_data = {
            "slope": slope,
            "rating": rating,
            "par": par,
            "source_fields": _source_fields(row),
        }
        courses[course]["tees"][tee] = tee_data

    return courses


def full_load_course_data(df: pd.DataFrame):
    data = convert_course_excel_to_json(df)
    existing, sha = read_document("data/course_data.json")
    if isinstance(existing, dict):
        for course, previous in existing.items():
            if not isinstance(previous, dict):
                continue
            if previous.get("archived") and course not in data:
                data[course] = dict(previous)
            course_info = data.get(course)
            if not isinstance(course_info, dict):
                continue
            if previous.get("archived"):
                course_info["archived"] = True
            for coordinate in ("latitude", "longitude"):
                if coordinate not in course_info and coordinate in previous:
                    course_info[coordinate] = previous[coordinate]
    save_versioned("data/course_data.json", data, sha=sha)


def delta_load_course_data(df: pd.DataFrame):
    existing, sha = read_document("data/course_data.json")
    if existing is None:
        existing = {}

    incoming = convert_course_excel_to_json(df)

    for course, data in incoming.items():
        if course not in existing:
            existing[course] = data
        else:
            existing[course].setdefault("tees", {})
            existing[course]["tees"].update(data["tees"])
            for coordinate in ("latitude", "longitude"):
                if coordinate in data:
                    existing[course][coordinate] = data[coordinate]

    save_versioned("data/course_data.json", existing, sha=sha)

# -------------------------------------------------------------------
# PLAYERS SECTION
# -------------------------------------------------------------------
def convert_players_excel_to_json(df):
    required_cols = ["Name", "membership_number", "Handicap Index Cap", "Email"]
    missing = [c for c in required_cols if c not in df.columns]
    if missing:
        raise ValueError(f"Missing required columns in Players.xlsx: {missing}")

    nickname_cols = ["Nick1", "Nick2", "Nick3", "Nick4"]
    for col in nickname_cols:
        if col not in df.columns:
            df[col] = None

    players = []

    for _, row in df.iterrows():
        name = safe_str(row.get("Name"))
        membership = safe_str(row.get("membership_number"))
        handicap_index = safe_float(row.get("Handicap Index Cap"))
        team = safe_str(row.get("Team")) if "Team" in df.columns else None

        if not name or not membership:
            continue

        player = {
            "name": name,
            "membership": membership,
            "handicap_index": handicap_index,
            "team": team,
            "email": safe_str(row.get("Email")),
            "Nick1": safe_str(row.get("Nick1")),
            "Nick2": safe_str(row.get("Nick2")),
            "Nick3": safe_str(row.get("Nick3")),
            "Nick4": safe_str(row.get("Nick4")),
            "source_fields": _source_fields(row),
        }
        players.append(player)

    return players


def full_load_players(df: pd.DataFrame):
    data = convert_players_excel_to_json(df)
    existing, sha = read_document("data/players.json")
    incoming_counts = Counter(p["membership"] for p in data)
    if any(count > 1 for count in incoming_counts.values()):
        raise ValueError("Player imports cannot contain duplicate membership numbers.")
    existing_counts = Counter(p["membership"] for p in (existing or []) if p.get("membership"))
    if any(count > 1 for count in existing_counts.values()):
        raise ValueError("Existing player records have duplicate membership numbers; resolve them before importing.")
    existing_map = {
        p["membership"]: p for p in (existing or [])
        if p.get("membership") and existing_counts[p["membership"]] == 1
    }
    incoming_members = set(incoming_counts)
    missing_active = [
        p for p in (existing or [])
        if p.get("membership") not in incoming_members and not p.get("archived")
    ]
    if missing_active:
        raise ValueError(
            "Full import omits active players. Include them or archive them first; "
            "player records are not deleted."
        )
    data = [merge_player_record(existing_map.get(p["membership"]), p) for p in data]
    data.extend(
        p for p in (existing or [])
        if p.get("archived") and p.get("membership") not in incoming_members
    )
    for index, player in enumerate(data):
        validate_player_record(player, data, index)
    save_versioned("data/players.json", data, sha=sha)

def delta_load_players(df: pd.DataFrame):
    existing, sha = read_document("data/players.json")
    if existing is None:
        existing = []

    incoming = convert_players_excel_to_json(df)
    existing_members = [p["membership"] for p in existing if p.get("membership")]
    if (
        len(set(existing_members)) != len(existing_members)
        or len({p["membership"] for p in incoming}) != len(incoming)
    ):
        raise ValueError("Player data contains duplicate membership numbers; resolve them before merging.")

    merged = list(existing)
    positions = {p["membership"]: index for index, p in enumerate(existing) if p.get("membership")}
    for p in incoming:
        position = positions.get(p["membership"])
        if position is None:
            merged.append(p)
        else:
            merged[position] = merge_player_record(merged[position], p)
    for index, player in enumerate(merged):
        validate_player_record(player, merged, index)
    save_versioned("data/players.json", merged, sha=sha)

# -------------------------------------------------------------------
# PAIRINGS SECTION
# -------------------------------------------------------------------
def extract_month_and_course(df: pd.DataFrame):
    header_text = safe_str(df.iloc[0, 0])

    if ":" in header_text:
        month_part, _ = header_text.split(":", 1)
        month_key = month_part.strip()
    else:
        month_key = "Unknown"

    if "-" in header_text:
        course = header_text.split("-")[-1].strip()
    else:
        course = "Unknown Course"

    return month_key, course


def convert_pairings_excel_to_json(df: pd.DataFrame):
    month_key, course = extract_month_and_course(df)

    source_df = df.copy()
    if source_df.shape[1] < 5:
        raise ValueError("Pairings data must contain at least five columns.")
    df = source_df.iloc[:, :5].copy()
    df.columns = ["Fourball", "Player 1", "Player 2", "Player 3", "Player 4"]

    fourballs = []

    for row_index, row in df.iterrows():
        fb_raw = safe_str(row.get("Fourball"))
        if not fb_raw.isdigit():
            continue

        fb_no = int(fb_raw)
        players = []
        for col in ["Player 1", "Player 2", "Player 3", "Player 4"]:
            name = safe_str(row.get(col))
            if name:
                players.append(name)

        if not players:
            continue

        fourballs.append({
            "fourball": fb_no,
            "players": players,
            "source_fields": _source_fields(source_df.loc[row_index]),
        })

    return month_key, {
        "course": course,
        "fourballs": fourballs,
    }


def _import_players():
    players, _ = read_document("data/players.json")
    if players is None:
        return []
    if not isinstance(players, list) or not all(isinstance(player, dict) for player in players):
        raise ValueError("Player data is unavailable; archived players cannot be checked.")
    return players


def _check_archived_import(names, recorded, players, month_key):
    blocked = blocked_archived_players(
        names, players, recorded, GOAMCalculator._month_sort_value(month_key)
    )
    if blocked:
        raise ValueError(
            f"Archived players cannot be added to {month_key}: {', '.join(blocked)}."
        )


def _pairing_names(month):
    return [
        player for group in month.get("fourballs", [])
        for player in group.get("players", [])
    ]


def full_load_pairings(df: pd.DataFrame):
    month_key, data = convert_pairings_excel_to_json(df)
    existing, sha = read_document("data/pairings.json")
    if existing is None:
        existing = {}
    if not isinstance(existing, dict):
        raise ValueError("Stored pairing data is invalid.")
    _check_archived_import(
        _pairing_names(data), _pairing_names(existing.get(month_key, {})),
        _import_players(), month_key,
    )
    save_versioned("data/pairings.json", {month_key: data}, sha=sha)

def delta_load_pairings(df: pd.DataFrame):
    existing, sha = read_document("data/pairings.json")
    if existing is None:
        existing = {}
    if not isinstance(existing, dict):
        raise ValueError("Stored pairing data is invalid.")

    month_key, data = convert_pairings_excel_to_json(df)

    _check_archived_import(
        _pairing_names(data), _pairing_names(existing.get(month_key, {})),
        _import_players(), month_key,
    )
    existing[month_key] = data
    save_versioned("data/pairings.json", existing, sha=sha)

# -------------------------------------------------------------------
# GOAM SCORES SECTION
# -------------------------------------------------------------------
LEGACY_SHEET_MONTH_MAP = {
    "Akasia": "Feb'26",
    "PGC": "Mar'26",
    "Kyalami": "Apr'26",
    "CopperLeaf": "May'26",
    "Services": "Jun'26",
    "July": "Jul'26",
    "August": "Aug'26",
    "September": "Sep'26",
    "October": "Oct'26",
}

# Explicit aliases for common sheet/content variations.
COURSE_ALIAS_MAP = {
    "blue valley": "BlueValley",
    "bluevalley": "BlueValley",
    "blue valley golf & country": "BlueValley",
    "par 3 - blue valley golf estate": "BlueValley",
    "pebble rock": "PebbleRock",
    "pebble rock country club": "PebbleRock",
    "pebblerock": "PebbleRock",
}


def _normalize_key(text):
    text = safe_str(text).lower()
    return "".join(ch for ch in text if ch.isalnum())


def _load_valid_course_names():
    valid = set()

    course_data, _ = read_document("data/course_data.json")
    if isinstance(course_data, dict):
        valid.update(safe_str(c) for c in course_data.keys() if safe_str(c))

    goam_scores, _ = read_document("data/goam_scores.json")
    if isinstance(goam_scores, dict):
        for month_data in goam_scores.values():
            if not isinstance(month_data, dict):
                continue
            course = safe_str(month_data.get("course"))
            if course:
                valid.add(course)

    valid.update(COURSE_ALIAS_MAP.values())
    return sorted(valid)


def _match_course_name(raw_value, valid_courses):
    value = safe_str(raw_value)
    if not value:
        return None

    key = _normalize_key(value)
    if not key:
        return None

    alias_lookup = {_normalize_key(k): v for k, v in COURSE_ALIAS_MAP.items()}
    if key in alias_lookup:
        return alias_lookup[key]

    # Allow matching when course appears inside longer text, e.g. "GOAM at Blue Valley".
    for alias_key, alias_value in alias_lookup.items():
        if alias_key and (alias_key in key or key in alias_key):
            return alias_value

    valid_lookup = {_normalize_key(c): c for c in valid_courses}
    if key in valid_lookup:
        return valid_lookup[key]

    for valid_key, valid_value in valid_lookup.items():
        if valid_key and (valid_key in key or key in valid_key):
            return valid_value

    return None


def _infer_course_name(sheet_name, df, valid_courses):
    sheet_raw = safe_str(sheet_name)
    if _normalize_key(sheet_raw) not in {"sheet1", "sheet01"}:
        matched = _match_course_name(sheet_raw, valid_courses)
        if matched:
            return matched

    # Try explicit course columns.
    course_col = next(
        (
            col for col in df.columns
            if safe_str(col).lower().replace("_", " ") in {"course", "course name"}
        ),
        None,
    )
    if course_col is not None:
        for value in df[course_col].tolist():
            matched = _match_course_name(value, valid_courses)
            if matched:
                return matched

        # Fallback: accept a non-empty explicit course value even if it is new.
        for value in df[course_col].tolist():
            raw_course = safe_str(value)
            if raw_course:
                return raw_course

    # Try the first few cells for headings like "GOAM at Blue Valley".
    probe = df.head(12).iloc[:, : min(8, len(df.columns))]
    for row in probe.itertuples(index=False):
        for cell in row:
            text = safe_str(cell)
            if not text:
                continue
            matched = _match_course_name(text, valid_courses)
            if matched:
                return matched

    # Last resort: if tab name is not a generic sheet label, use it as course.
    if _normalize_key(sheet_raw) not in {"", "sheet1", "sheet01"}:
        return sheet_raw

    return None


def _normalize_month_key(raw_value, default_year=None):
    value = safe_str(raw_value)
    if not value:
        return None

    value = value.replace("’", "'")

    # Already in GOAM format.
    try:
        dt = datetime.strptime(value, "%b'%y")
        return dt.strftime("%b'%y")
    except Exception:
        pass

    parse_formats = [
        "%B", "%b",
        "%B %Y", "%b %Y", "%B %y", "%b %y",
        "%B-%Y", "%b-%Y", "%B-%y", "%b-%y",
        "%Y-%m", "%Y/%m", "%m/%Y", "%m/%y",
    ]

    for fmt in parse_formats:
        try:
            dt = datetime.strptime(value, fmt)
            if fmt in {"%B", "%b"}:
                dt = dt.replace(year=default_year or datetime.now().year)
            return dt.strftime("%b'%y")
        except Exception:
            continue

    return None


def _infer_month_key(sheet_name, df):
    # Primary rule: use the worksheet tab name as the month key.
    sheet_raw = safe_str(sheet_name)
    if _normalize_key(sheet_raw) not in {"", "sheet1", "sheet01"}:
        return sheet_raw

    # Fallback for generic tab names only.
    month_col = next((c for c in df.columns if safe_str(c).lower() == "month"), None)
    if month_col is not None:
        for value in df[month_col].tolist():
            raw_value = safe_str(value)
            if raw_value:
                return raw_value

    # Legacy fallback keeps historical workbook compatibility.
    if sheet_name in LEGACY_SHEET_MONTH_MAP:
        return LEGACY_SHEET_MONTH_MAP[sheet_name]

    # Keep data load moving even when month cannot be inferred.
    return safe_str(sheet_name) or "Unknown"


def compute_derived_fields(players):
    if not players:
        return {
            "best_gross": None,
            "best_nett": None,
            "ox_nau": None,
            "placements": [],
            "liv_totals": {},
            "pool_winner": None,
            "fines_total": 0,
        }

    gross_players = [
        p for p in players
        if p.get("strokes") is not None
        and p.get("strokes") != ""
    ]
    best_gross = (
        min(gross_players, key=lambda p: p["strokes"]).get("name")
        if gross_players else None
    )

    for p in players:
        hcp = p.get("handicap")
        strokes = p.get("strokes")
        if hcp not in [None, "", 0] and strokes not in [None, ""]:
            try:
                p["nett"] = int(strokes) - int(hcp)
            except Exception:
                p["nett"] = None
        else:
            p["nett"] = None

    nett_players = [p for p in players if p.get("nett") is not None]
    best_nett = min(nett_players, key=lambda p: p["nett"])["name"] if nett_players else None

    ips_players = [
        p for p in players
        if p.get("ips") is not None
        and p.get("ips") != ""
    ]
    ox_nau = (
        min(ips_players, key=lambda p: p["ips"]).get("name")
        if ips_players else None
    )

    placements_sorted = sorted(
        ips_players,
        key=lambda p: p.get("ips", 0),
        reverse=True,
    )
    placements = [
        {"position": i + 1, "name": p.get("name"), "ips": p.get("ips")}
        for i, p in enumerate(placements_sorted)
    ]

    team_map = {}
    for p in players:
        team = p.get("team", "")
        ips = p.get("ips", 0) or 0
        team_map.setdefault(team, []).append(ips)

    liv_totals = {
        team: sum(sorted(ips_list, reverse=True)[:3])
        for team, ips_list in team_map.items()
        if team
    }

    pool_players = [p for p in players if p.get("pool_payouts")]
    pool_winner = max(pool_players, key=lambda p: p.get("pool_payouts", 0)).get("name") if pool_players else None

    fines_total = sum([p.get("fines", 0) or 0 for p in players])

    return {
        "best_gross": best_gross,
        "best_nett": best_nett,
        "ox_nau": ox_nau,
        "placements": placements,
        "liv_totals": liv_totals,
        "pool_winner": pool_winner,
        "fines_total": fines_total,
    }


def convert_goam_scores_workbook_to_json(xls: dict):
    result = {}
    skipped = []
    valid_courses = _load_valid_course_names()

    for sheet_name, df in xls.items():
        generic_sheet = _normalize_key(sheet_name) in {"sheet1", "sheet01"}
        has_month_column = any(safe_str(column).lower() == "month" for column in df.columns)
        has_course_column = any(
            safe_str(column).lower().replace("_", " ") in {"course", "course name"}
            for column in df.columns
        )
        if generic_sheet and not (has_month_column and has_course_column):
            skipped.append(
                {
                    "sheet": safe_str(sheet_name),
                    "reason": "Sheet1 is ignored by rule",
                }
            )
            continue

        month_key = _infer_month_key(sheet_name, df)
        course_name = _infer_course_name(sheet_name, df, valid_courses)
        if not course_name:
            skipped.append(
                {
                    "sheet": safe_str(sheet_name),
                    "reason": "No valid course name found in sheet content or alias mapping",
                }
            )
            continue

        df = df.copy()
        df.columns = [safe_str(c) for c in df.columns]

        players = []
        for _, row in df.iterrows():
            name = safe_str(row.get("Name"))
            if not name:
                continue

            strokes = safe_int(row.get("Strokes"), default=None)
            ips = safe_int(row.get("IPS"), default=None)
            team = safe_str(row.get("LIV"))

            player = {
                "name": name,
                "strokes": strokes,
                "ips": ips,
                "team": team,
                "source_fields": _source_fields(row),
            }

            for col in ["Handicap", "NP1", "NP2", "LD1", "LD2", "BG", "BN",
                        "Pool Bet", "Pool Payouts", "Fines"]:
                if col in df.columns:
                    key = col.lower().replace(" ", "_")
                    player[key] = safe_int(row.get(col))

            players.append(player)

        derived = compute_derived_fields(players)

        result[month_key] = {
            "course": course_name,
            "players": players,
            **derived,
        }

    return result, skipped


def full_load_goam_scores(xls: dict):
    data, skipped = convert_goam_scores_workbook_to_json(xls)
    loaded_count = len(data)
    if loaded_count == 0:
        return 0, skipped

    existing, sha = read_document("data/goam_scores.json")
    if existing is None:
        existing = {}
    if not isinstance(existing, dict):
        raise ValueError("Stored score data is invalid.")
    players = _import_players()
    for month, record in data.items():
        _check_archived_import(
            [player["name"] for player in record.get("players", [])],
            [player["name"] for player in existing.get(month, {}).get("players", [])],
            players, month,
        )
    save_versioned("data/goam_scores.json", data, sha=sha)
    return loaded_count, skipped



def delta_load_goam_scores(xls: dict, duplicate_mode="overwrite"):
    existing, sha = read_document("data/goam_scores.json")
    if existing is None:
        existing = {}
    if not isinstance(existing, dict):
        raise ValueError("Stored score data is invalid.")

    incoming, skipped = convert_goam_scores_workbook_to_json(xls)
    loaded_count = len(incoming)
    if loaded_count == 0:
        return 0, skipped, []

    skipped_duplicates = []
    players = _import_players()

    for month, data in incoming.items():
        if month in existing and duplicate_mode == "skip":
            skipped_duplicates.append(month)
            continue
        _check_archived_import(
            [player["name"] for player in data.get("players", [])],
            [player["name"] for player in existing.get(month, {}).get("players", [])],
            players, month,
        )
        existing[month] = data

    loaded_count = loaded_count - len(skipped_duplicates)
    if loaded_count == 0:
        return 0, skipped, skipped_duplicates

    save_versioned("data/goam_scores.json", existing, sha=sha)
    return loaded_count, skipped, skipped_duplicates


def _validate_scores_csv(frame):
    month_column = next(
        (column for column in frame.columns if safe_str(column).lower() == "month"),
        None,
    )
    course_column = next(
        (
            column
            for column in frame.columns
            if safe_str(column).lower().replace("_", " ") in {"course", "course name"}
        ),
        None,
    )
    if month_column is None or course_column is None:
        raise ValueError("GOAM Scores CSV files must include Month and Course columns.")

    months = {safe_str(value) for value in frame[month_column] if safe_str(value)}
    courses = {safe_str(value) for value in frame[course_column] if safe_str(value)}
    if len(months) != 1 or len(courses) != 1:
        raise ValueError(
            "Each GOAM Scores CSV must contain exactly one non-empty Month and Course."
        )

    normalized_columns = {
        safe_str(column).lower().replace("_", " ").strip(): column
        for column in frame.columns
    }
    if "name" not in normalized_columns:
        raise ValueError("GOAM Scores CSV files must include a Name column.")
    if "strokes" not in normalized_columns:
        raise ValueError("GOAM Scores CSV files must include a Strokes column.")
    if "ips" not in normalized_columns:
        raise ValueError("GOAM Scores CSV files must include an IPS column.")

    required_fields = [
        normalized_columns["name"],
        normalized_columns["strokes"],
        normalized_columns["ips"],
    ]
    for row_index, row in frame.iterrows():
        name = safe_str(row.get(normalized_columns["name"]))
        if not name:
            continue
        for column in required_fields:
            if safe_str(row.get(column)) == "":
                raise ValueError(
                    f"GOAM Scores CSV row {row_index + 2} has a missing {safe_str(column)} value."
                )


# -------------------------------------------------------------------
# MAIN PAGE
# -------------------------------------------------------------------
def show_data_manager_page():
    st.title("📂 Data Manager (Admin Only)")
    st.caption(
        "Excel and CSV uploads are saved to PostgreSQL tables, which are the "
        "source of data for the app."
    )

    # ---------------- COURSES ----------------
    st.subheader("📘 Course Information")
    st.caption(
        "Optional Latitude and Longitude columns (decimal degrees) place courses "
        "on the Course Map. Provide both coordinates; values can be repeated for each tee."
    )
    uploaded = st.file_uploader(
        "Upload Course Information (.xlsx or .csv)", type=["xlsx", "csv"]
    )
    mode = st.radio("Load Mode", ["FULL", "DELTA"])

    if st.button("Process Course Data"):
        if not uploaded:
            st.error("Please upload a Course Information .xlsx or .csv file.")
        else:
            try:
                df = read_uploaded_table(uploaded)
                if mode == "FULL":
                    full_load_course_data(df)
                    st.success("Course data fully replaced in PostgreSQL.")
                else:
                    delta_load_course_data(df)
                    st.success("Course data merged in PostgreSQL.")

                data, sha = read_document("data/course_data.json")
                st.session_state["course_data"] = data
                st.session_state["course_data_sha"] = sha

            except Exception as e:
                st.error(f"Error processing course data: {e}")

    st.markdown("---")

    # ---------------- PLAYERS ----------------
    st.subheader("👥 Players")
    uploaded_players = st.file_uploader(
        "Upload Players (.xlsx or .csv)", type=["xlsx", "csv"], key="players_upload"
    )
    mode_players = st.radio("Load Mode (Players)", ["FULL", "DELTA"], key="players_mode")

    if st.button("Process Player Data"):
        if not uploaded_players:
            st.error("Please upload a Players .xlsx or .csv file.")
        else:
            try:
                df = read_uploaded_table(uploaded_players)
                if mode_players == "FULL":
                    full_load_players(df)
                    st.success("Players fully replaced in PostgreSQL.")
                else:
                    delta_load_players(df)
                    st.success("Players merged in PostgreSQL.")

                data, sha = read_document("data/players.json")
                st.session_state["players"] = data
                st.session_state["players_sha"] = sha

            except Exception as e:
                st.error(f"Error processing player data: {e}")

    st.markdown("---")

    # ---------------- PAIRINGS ----------------
    st.subheader("⛳ Pairings (GOAM 4-Ball)")
    uploaded_pairings = st.file_uploader(
        "Upload Pairings (.xlsx or .csv)", type=["xlsx", "csv"], key="pairings_upload"
    )
    mode_pairings = st.radio("Load Mode (Pairings)", ["FULL", "DELTA"], key="pairings_mode")

    if st.button("Process Pairing Data"):
        if not uploaded_pairings:
            st.error("Please upload a Pairings .xlsx or .csv file.")
        else:
            try:
                df = read_uploaded_table(uploaded_pairings)
                if mode_pairings == "FULL":
                    full_load_pairings(df)
                    st.success("Pairings fully replaced in PostgreSQL.")
                else:
                    delta_load_pairings(df)
                    st.success("Pairings merged in PostgreSQL.")

                data, sha = read_document("data/pairings.json")
                st.session_state["pairings"] = data
                st.session_state["pairings_sha"] = sha

            except Exception as e:
                st.error(f"Error processing pairing data: {e}")

    st.markdown("---")

    # ---------------- GOAM SCORES ----------------
    st.subheader("📘 GOAM Scores 2026 (with derived fields)")
    uploaded_scores = st.file_uploader(
        "Upload GOAM Scores (.xlsx or .csv)",
        type=["xlsx", "csv"],
        key="goam_scores_upload",
    )
    st.caption(
        "A GOAM Scores CSV must include Month and Course columns. "
        "Excel workbooks use their worksheet names."
    )
    mode_scores = st.radio("Load Mode (GOAM Scores)", ["FULL", "DELTA"], key="goam_scores_mode")
    duplicate_mode = st.radio(
        "If a month tab already exists in GOAM scores:",
        ["Overwrite existing", "Skip duplicate"],
        index=0,
        key="goam_scores_duplicate_mode",
        horizontal=True,
    )

    if st.button("Process GOAM Scores 2026"):
        if not uploaded_scores:
            st.error("Please upload a GOAM Scores .xlsx or .csv file.")
        else:
            try:
                xls = read_uploaded_sheets(uploaded_scores)
                if uploaded_scores.name.lower().endswith(".csv"):
                    _validate_scores_csv(xls["Sheet1"])

                existing_scores, _ = read_document("data/goam_scores.json")
                if not isinstance(existing_scores, dict):
                    existing_scores = {}

                incoming_preview, _preview_skipped = convert_goam_scores_workbook_to_json(xls)
                duplicate_months = sorted([m for m in incoming_preview.keys() if m in existing_scores])

                if duplicate_months:
                    st.warning(
                        "Duplicate month tab names detected: "
                        + ", ".join(duplicate_months)
                    )

                if mode_scores == "FULL":
                    loaded_count, skipped = full_load_goam_scores(xls)
                    if loaded_count == 0:
                        st.error(
                            "No valid GOAM score sheets were loaded. Existing scores were not changed."
                        )
                    else:
                        st.success(
                            f"GOAM scores in PostgreSQL were replaced with {loaded_count} month sheet(s)."
                        )
                    skipped_duplicates = []
                else:
                    duplicate_policy = "overwrite" if duplicate_mode == "Overwrite existing" else "skip"
                    loaded_count, skipped, skipped_duplicates = delta_load_goam_scores(
                        xls,
                        duplicate_mode=duplicate_policy,
                    )
                    if loaded_count == 0:
                        st.error(
                            "No valid GOAM score sheets were loaded. Existing scores were not changed."
                        )
                    else:
                        st.success(
                            f"GOAM scores in PostgreSQL were merged with {loaded_count} month sheet(s)."
                        )

                if skipped_duplicates:
                    st.warning(
                        "Skipped duplicate month tabs: " + ", ".join(sorted(skipped_duplicates))
                    )

                if skipped:
                    st.warning(
                        "Some sheets were skipped because no valid course name could be inferred "
                        "from sheet content or alias mapping."
                    )
                    st.dataframe(pd.DataFrame(skipped), hide_index=True, use_container_width=True)

                if loaded_count == 0:
                    return

                data, sha = read_document("data/goam_scores.json")
                st.session_state["goam_scores"] = data
                st.session_state["goam_scores_sha"] = sha

            except Exception as e:
                st.error(f"Error processing GOAM scores: {e}")

    st.markdown("---")

    # ---------------- DOWNLOAD SECTION ----------------
    st.subheader("⬇️ Download Data Files (CSV Format)")

    data_files = {
        "Course Data": "data/course_data.json",
        "Players": "data/players.json",
        "Pairings": "data/pairings.json",
        "GOAM Scores": "data/goam_scores.json",
    }

    for label, path in data_files.items():
        try:
            data, sha = read_document(path)

            if isinstance(data, dict):
                df = pd.json_normalize(data, sep="_")
            elif isinstance(data, list):
                df = pd.DataFrame(data)
            else:
                st.warning(f"Unsupported format in {label}")
                continue

            csv_bytes = df.to_csv(index=False).encode("utf-8")

            st.download_button(
                label=f"Download {label} (CSV)",
                data=csv_bytes,
                file_name=f"{label.replace(' ', '_').lower()}.csv",
                mime="text/csv",
                use_container_width=True
            )

        except Exception as e:
            st.error(f"Error converting {label} to CSV: {e}")
