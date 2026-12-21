"""Import the existing app's local data into an empty PostgreSQL database."""

import argparse
import json
import re
from pathlib import Path

from psycopg.types.json import Jsonb

from auth.auth import normalize_username
from migrate_usernames import load_mapping, migrated_user, validate_accounts
from utils.relational_documents import RELATIONAL_DOCUMENTS, write_relational_document
from utils.storage import connect, initialize


DOCUMENTS = {
    "course_data.json": dict,
    "players.json": list,
    "pairings.json": dict,
    "goam_scores.json": dict,
    "scorecard_template.json": list,
}
OPTIONAL_DOCUMENTS = {"generated_scorecard.json": dict, "goam_rounds.json": dict}


def parse_legacy_constant(value):
    if value == "NaN":
        return None
    raise ValueError(f"Unsupported JSON numeric constant: {value}")


def load_import(data_dir, mapping):
    documents = {}
    for name, expected_type in {**DOCUMENTS, **OPTIONAL_DOCUMENTS}.items():
        path = data_dir / name
        if not path.exists() and name in OPTIONAL_DOCUMENTS:
            continue
        with path.open(encoding="utf-8-sig") as file:
            data = json.load(file, parse_constant=parse_legacy_constant)
        if not isinstance(data, expected_type):
            raise ValueError(f"{name} must contain a {expected_type.__name__}.")
        json.dumps(data, allow_nan=False)
        documents[f"data/{name}"] = data

    with (data_dir / "user.json").open(encoding="utf-8-sig") as file:
        users = json.load(file, parse_constant=parse_legacy_constant)
    if not isinstance(users, dict) or not users:
        raise ValueError("user.json must contain at least one account.")
    validate_accounts(mapping, list(users))
    normalized = {}
    for raw_email, record in users.items():
        email = raw_email.strip().lower()
        if not re.fullmatch(r"[^@/\\\s]+@[^@/\\\s]+\.[^@/\\\s]+", email):
            raise ValueError("user.json contains an invalid email address.")
        if email in normalized or not isinstance(record, dict):
            raise ValueError("user.json contains duplicate or invalid accounts.")
        password_hash = record.get("password_hash")
        if not isinstance(password_hash, str) or not re.fullmatch(r"\$2[aby]\$\d\d\$[./A-Za-z0-9]{53}", password_hash):
            raise ValueError(f"Account {email} is missing a valid bcrypt password_hash.")
        if record.get("role") not in ("admin", "member"):
            raise ValueError(f"Account {email} has an invalid role.")
        clean = migrated_user(record, mapping[email])
        json.dumps(clean, allow_nan=False)
        photo_path = data_dir / "profile_photos" / f"{email}.jpg"
        photo = photo_path.read_bytes() if photo_path.exists() else None
        normalized[email] = (clean, photo)
    if not any(user.get("role") == "admin" and user.get("verified") for user, _ in normalized.values()):
        raise ValueError("At least one verified administrator is required.")
    return documents, normalized


def migrate(data_dir, mapping_path):
    mapping = load_mapping(mapping_path)
    documents, users = load_import(data_dir, mapping)
    initialize()
    with connect() as conn:
        conn.execute(
            "LOCK TABLE goam_dataset_versions, goam_documents, goam_users, "
            "goam_login_attempts, goam_handicap_lookup_runs IN EXCLUSIVE MODE"
        )
        if conn.execute(
            "SELECT EXISTS (SELECT 1 FROM goam_dataset_versions) OR "
            "EXISTS (SELECT 1 FROM goam_documents) OR "
            "EXISTS (SELECT 1 FROM goam_users) OR "
            "EXISTS (SELECT 1 FROM goam_login_attempts) OR "
            "EXISTS (SELECT 1 FROM goam_handicap_lookup_runs)"
        ).fetchone()[0]:
            raise RuntimeError("Database is not empty. Import refused; existing data was not changed.")
        for name, data in documents.items():
            if name in RELATIONAL_DOCUMENTS:
                write_relational_document(conn, name, data)
                conn.execute(
                    "INSERT INTO goam_dataset_versions (name, version) VALUES (%s, 1)",
                    (name,),
                )
            else:
                conn.execute(
                    "INSERT INTO goam_documents (name, data) VALUES (%s, %s)",
                    (name, Jsonb(data)),
                )
        for email, (user, photo) in users.items():
            conn.execute("INSERT INTO goam_users (username, data, photo) VALUES (%s, %s, %s)",
                         (normalize_username(mapping[email]["username"]), Jsonb(user), photo))
    print(f"Imported {len(documents)} documents and {len(users)} accounts.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True, help="Existing GOAM data directory")
    parser.add_argument("--mapping", type=Path, required=True, help="Private JSON username mapping")
    args = parser.parse_args()
    migrate(args.data_dir, args.mapping)
