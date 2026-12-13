"""Translate application document shapes to and from relational PostgreSQL rows."""

from psycopg.types.json import Jsonb


RELATIONAL_DOCUMENTS = {
    "data/course_data.json",
    "data/players.json",
    "data/pairings.json",
    "data/goam_scores.json",
    "data/scorecard_template.json",
    "data/generated_scorecard.json",
    "data/goam_rounds.json",
}


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _python_number(value):
    if value is None:
        return None
    value = float(value)
    return int(value) if value.is_integer() else value


def write_relational_document(conn, name, data):
    if name == "data/course_data.json":
        _write_courses(conn, data)
    elif name == "data/players.json":
        _write_players(conn, data)
    elif name == "data/pairings.json":
        _write_pairings(conn, data)
    elif name == "data/goam_scores.json":
        _write_scores(conn, data)
    elif name == "data/scorecard_template.json":
        _write_scorecard_template(conn, data)
    elif name == "data/generated_scorecard.json":
        _write_generated_scorecard(conn, data)
    elif name == "data/goam_rounds.json":
        _write_rounds(conn, data)


def read_relational_document(conn, name):
    if name == "data/course_data.json":
        return _read_courses(conn)
    if name == "data/players.json":
        return _read_players(conn)
    if name == "data/pairings.json":
        return _read_pairings(conn)
    if name == "data/goam_scores.json":
        return _read_scores(conn)
    if name == "data/scorecard_template.json":
        return _read_scorecard_template(conn)
    if name == "data/generated_scorecard.json":
        return _read_generated_scorecard(conn)
    if name == "data/goam_rounds.json":
        return _read_rounds(conn)
    raise ValueError(f"Unknown relational document: {name}")


def _write_courses(conn, data):
    if not isinstance(data, dict):
        raise ValueError("Course data must be an object.")
    conn.execute("DELETE FROM goam_courses")
    for row_order, (name, info) in enumerate(data.items()):
        if not isinstance(info, dict):
            raise ValueError(f"Course {name} must be an object.")
        tees = info.get("tees", {})
        if not isinstance(tees, dict):
            raise ValueError(f"Tees for {name} must be an object.")
        conn.execute(
            "INSERT INTO goam_courses "
            "(course_name, row_order, latitude, longitude, archived, attributes) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (
                name,
                row_order,
                _number(info.get("latitude")),
                _number(info.get("longitude")),
                bool(info.get("archived")),
                Jsonb({
                    key: value
                    for key, value in info.items()
                    if key not in {"tees", "latitude", "longitude", "archived"}
                }),
            ),
        )
        for tee_order, (tee_name, tee) in enumerate(tees.items()):
            if not isinstance(tee, dict):
                raise ValueError(f"Tee {tee_name} for {name} must be an object.")
            par = _number(tee.get("par"))
            conn.execute(
                "INSERT INTO goam_course_tees "
                "(course_name, tee_name, row_order, slope, rating, par, attributes) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (
                    name,
                    tee_name,
                    tee_order,
                    _number(tee.get("slope")),
                    _number(tee.get("rating")),
                    int(par) if par is not None and par.is_integer() else None,
                    Jsonb({
                        key: value
                        for key, value in tee.items()
                        if key not in {"slope", "rating", "par"}
                    }),
                ),
            )


def _read_courses(conn):
    courses = {}
    rows = conn.execute(
        "SELECT course_name, latitude, longitude, archived, attributes "
        "FROM goam_courses ORDER BY row_order"
    ).fetchall()
    for name, latitude, longitude, archived, attributes in rows:
        info = dict(attributes)
        if latitude is not None:
            info["latitude"] = latitude
        if longitude is not None:
            info["longitude"] = longitude
        if archived:
            info["archived"] = True
        info["tees"] = {}
        courses[name] = info
    rows = conn.execute(
        "SELECT course_name, tee_name, slope, rating, par, attributes "
        "FROM goam_course_tees "
        "ORDER BY course_name, row_order"
    ).fetchall()
    for course_name, tee_name, slope, rating, par, attributes in rows:
        tee = dict(attributes)
        tee["slope"] = _python_number(slope)
        tee["rating"] = _python_number(rating)
        tee["par"] = par
        courses[course_name]["tees"][tee_name] = tee
    return courses


def _write_players(conn, data):
    if not isinstance(data, list):
        raise ValueError("Player data must be a list.")
    conn.execute("DELETE FROM goam_players")
    for row_order, player in enumerate(data):
        if not isinstance(player, dict):
            raise ValueError("Every player record must be an object.")
        conn.execute(
            "INSERT INTO goam_players "
            "(row_order, membership, name, team, handicap_index, email, "
            "nick1, nick2, nick3, nick4, attributes) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                row_order,
                player.get("membership"),
                player.get("name"),
                player.get("team"),
                _number(player.get("handicap_index")),
                player.get("email"),
                player.get("Nick1"),
                player.get("Nick2"),
                player.get("Nick3"),
                player.get("Nick4"),
                Jsonb(player),
            ),
        )


def _read_players(conn):
    players = []
    rows = conn.execute(
        "SELECT membership, name, team, handicap_index, email, nick1, nick2, "
        "nick3, nick4, attributes FROM goam_players ORDER BY row_order"
    ).fetchall()
    for membership, name, team, handicap_index, email, nick1, nick2, nick3, nick4, attributes in rows:
        player = dict(attributes)
        player.update({
            "membership": membership,
            "name": name,
            "team": team,
            "handicap_index": _python_number(handicap_index),
            "email": email,
            "Nick1": nick1,
            "Nick2": nick2,
            "Nick3": nick3,
            "Nick4": nick4,
        })
        players.append(player)
    return players


def _write_pairings(conn, data):
    if not isinstance(data, dict):
        raise ValueError("Pairings data must be an object.")
    conn.execute("DELETE FROM goam_pairing_months")
    for month_order, (month_key, month) in enumerate(data.items()):
        if not isinstance(month, dict):
            raise ValueError(f"Pairings for {month_key} must be an object.")
        fourballs = month.get("fourballs", [])
        if not isinstance(fourballs, list):
            raise ValueError(f"Fourballs for {month_key} must be a list.")
        conn.execute(
            "INSERT INTO goam_pairing_months "
            "(month_key, row_order, course, attributes) VALUES (%s, %s, %s, %s)",
            (
                month_key,
                month_order,
                month.get("course"),
                Jsonb({key: value for key, value in month.items() if key != "fourballs"}),
            ),
        )
        for group_order, group in enumerate(fourballs):
            if not isinstance(group, dict):
                raise ValueError(f"Fourball in {month_key} must be an object.")
            players = group.get("players", [])
            if not isinstance(players, list):
                raise ValueError(f"Players in a fourball for {month_key} must be a list.")
            conn.execute(
                "INSERT INTO goam_pairing_fourballs "
                "(month_key, row_order, fourball, attributes) "
                "VALUES (%s, %s, %s, %s)",
                (
                    month_key,
                    group_order,
                    group.get("fourball"),
                    Jsonb({key: value for key, value in group.items() if key != "players"}),
                ),
            )
            for player_order, player in enumerate(players):
                conn.execute(
                    "INSERT INTO goam_pairing_players "
                    "(month_key, fourball_order, row_order, player_name) "
                    "VALUES (%s, %s, %s, %s)",
                    (month_key, group_order, player_order, player),
                )


def _read_pairings(conn):
    pairings = {}
    months = conn.execute(
        "SELECT month_key, course, attributes FROM goam_pairing_months ORDER BY row_order"
    ).fetchall()
    for month_key, course, attributes in months:
        month = dict(attributes)
        month["course"] = course
        month["fourballs"] = []
        pairings[month_key] = month
    groups = conn.execute(
        "SELECT month_key, row_order, fourball, attributes FROM goam_pairing_fourballs "
        "ORDER BY month_key, row_order"
    ).fetchall()
    for month_key, _, fourball, attributes in groups:
        group = dict(attributes)
        group["fourball"] = fourball
        group["players"] = []
        pairings[month_key]["fourballs"].append(group)
    players = conn.execute(
        "SELECT month_key, fourball_order, player_name FROM goam_pairing_players "
        "ORDER BY month_key, fourball_order, row_order"
    ).fetchall()
    for month_key, group_order, player_name in players:
        pairings[month_key]["fourballs"][group_order]["players"].append(player_name)
    return pairings


def _write_scores(conn, data):
    if not isinstance(data, dict):
        raise ValueError("GOAM scores must be an object.")
    conn.execute("DELETE FROM goam_score_months")
    for month_order, (month_key, month) in enumerate(data.items()):
        if not isinstance(month, dict):
            raise ValueError(f"Score data for {month_key} must be an object.")
        players = month.get("players", [])
        if not isinstance(players, list):
            raise ValueError(f"Players for {month_key} must be a list.")
        conn.execute(
            "INSERT INTO goam_score_months "
            "(month_key, row_order, course, best_gross, best_nett, ox_nau, "
            "pool_winner, fines_total, attributes) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                month_key,
                month_order,
                month.get("course"),
                month.get("best_gross"),
                month.get("best_nett"),
                month.get("ox_nau"),
                month.get("pool_winner"),
                _number(month.get("fines_total")),
                Jsonb({key: value for key, value in month.items() if key != "players"}),
            ),
        )
        for player_order, player in enumerate(players):
            if not isinstance(player, dict):
                raise ValueError(f"Every score row in {month_key} must be an object.")
            conn.execute(
                "INSERT INTO goam_score_players "
                "(month_key, row_order, name, strokes, ips, team, handicap, nett, attributes) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    month_key,
                    player_order,
                    player.get("name"),
                    _number(player.get("strokes")),
                    _number(player.get("ips")),
                    player.get("team"),
                    _number(player.get("handicap")),
                    _number(player.get("nett")),
                    Jsonb(player),
                ),
            )


def _read_scores(conn):
    scores = {}
    months = conn.execute(
        "SELECT month_key, course, best_gross, best_nett, ox_nau, pool_winner, "
        "fines_total, attributes FROM goam_score_months ORDER BY row_order"
    ).fetchall()
    month_fields = ("course", "best_gross", "best_nett", "ox_nau", "pool_winner", "fines_total")
    for row in months:
        month_key, *values, attributes = row
        month = dict(attributes)
        month.update(dict(zip(month_fields, values)))
        month["fines_total"] = _python_number(month["fines_total"])
        month["players"] = []
        scores[month_key] = month
    players = conn.execute(
        "SELECT month_key, name, strokes, ips, team, handicap, nett, attributes "
        "FROM goam_score_players "
        "ORDER BY month_key, row_order"
    ).fetchall()
    for month_key, name, strokes, ips, team, handicap, nett, attributes in players:
        player = dict(attributes)
        player.update({
            "name": name,
            "strokes": _python_number(strokes),
            "ips": _python_number(ips),
            "team": team,
            "handicap": _python_number(handicap),
            "nett": _python_number(nett),
        })
        scores[month_key]["players"].append(player)
    return scores


def _write_scorecard_template(conn, data):
    if not isinstance(data, list):
        raise ValueError("Scorecard template must be a list.")
    conn.execute("DELETE FROM goam_scorecard_template_rows")
    for row_order, row in enumerate(data):
        conn.execute(
            "INSERT INTO goam_scorecard_template_rows (row_order, attributes) "
            "VALUES (%s, %s)",
            (row_order, Jsonb(row)),
        )


def _read_scorecard_template(conn):
    return [
        attributes
        for (attributes,) in conn.execute(
            "SELECT attributes FROM goam_scorecard_template_rows ORDER BY row_order"
        ).fetchall()
    ]


def _write_generated_scorecard(conn, data):
    conn.execute("DELETE FROM goam_generated_scorecards")
    if data is None:
        return
    if not isinstance(data, dict):
        raise ValueError("Generated scorecard must be an object.")
    conn.execute(
        "INSERT INTO goam_generated_scorecards (id, month_key, course, attributes) "
        "VALUES (1, %s, %s, %s)",
        (data.get("month_key"), data.get("course"), Jsonb(data)),
    )


def _read_generated_scorecard(conn):
    row = conn.execute(
        "SELECT attributes FROM goam_generated_scorecards WHERE id = 1"
    ).fetchone()
    return row[0] if row else None


def _write_rounds(conn, data):
    if not isinstance(data, dict):
        raise ValueError("GOAM rounds must be an object.")
    conn.execute("DELETE FROM goam_rounds")
    for row_order, (round_key, round_data) in enumerate(data.items()):
        conn.execute(
            "INSERT INTO goam_rounds (round_key, row_order, attributes) "
            "VALUES (%s, %s, %s)",
            (round_key, row_order, Jsonb(round_data)),
        )


def _read_rounds(conn):
    return {
        round_key: attributes
        for round_key, attributes in conn.execute(
            "SELECT round_key, attributes FROM goam_rounds ORDER BY row_order"
        ).fetchall()
    }
