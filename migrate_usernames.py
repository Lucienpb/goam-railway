"""Migrate existing email-based accounts to manually assigned usernames."""

import argparse
import json
from pathlib import Path

from psycopg.types.json import Jsonb

from auth.auth import normalize_username, valid_username
from utils.storage import connect


def load_mapping(path):
    with path.open(encoding="utf-8-sig") as file:
        raw = json.load(file)
    if not isinstance(raw, dict) or not raw:
        raise ValueError("The username mapping must be a nonempty JSON object.")
    mapping = {}
    usernames = set()
    for email, assignment in raw.items():
        if not isinstance(email, str) or not isinstance(assignment, dict):
            raise ValueError("Each mapping must contain an email and an assignment object.")
        email = email.strip().lower()
        username = assignment.get("username")
        name = assignment.get("name")
        if not email or email in mapping:
            raise ValueError("The mapping contains an empty or duplicate email.")
        if not isinstance(username, str) or not valid_username(username.strip()):
            raise ValueError("Each assigned username must use the format Name.Surname.")
        username = username.strip()
        normalized = normalize_username(username)
        if normalized in usernames:
            raise ValueError("Assigned usernames must be unique, ignoring case.")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
            raise ValueError("Each assignment must include a full name of at most 120 characters.")
        if any(ord(char) < 32 for char in name):
            raise ValueError("Assigned names cannot contain control characters.")
        mapping[email] = {"username": username, "name": name.strip()}
        usernames.add(normalized)
    return mapping


def validate_accounts(mapping, emails):
    normalized = [email.strip().lower() for email in emails]
    if len(set(normalized)) != len(normalized):
        raise ValueError("Existing accounts contain duplicate email addresses.")
    if set(normalized) != set(mapping):
        raise ValueError("The mapping must match every existing account exactly once.")


def migrated_user(user, assignment):
    clean = {
        key: value for key, value in user.items()
        if "email" not in key.lower() and key != "password"
    }
    clean["name"] = assignment["name"]
    clean["username_display"] = assignment["username"]
    return clean


def migrate_usernames(mapping_path):
    mapping = load_mapping(mapping_path)
    with connect() as conn:
        conn.execute("LOCK TABLE goam_users, goam_login_attempts IN ACCESS EXCLUSIVE MODE")
        rows = conn.execute("SELECT email, data FROM goam_users").fetchall()
        validate_accounts(mapping, [email for email, _ in rows])
        if not any(user.get("role") == "admin" and user.get("verified") for _, user in rows):
            raise ValueError("At least one verified administrator is required.")
        for email, user in rows:
            assignment = mapping[email.strip().lower()]
            conn.execute(
                "UPDATE goam_users SET email = %s, data = %s WHERE email = %s",
                (normalize_username(assignment["username"]), Jsonb(migrated_user(user, assignment)), email),
            )
        conn.execute("DELETE FROM goam_login_attempts")
        conn.execute("ALTER TABLE goam_users RENAME COLUMN email TO username")
        conn.execute("ALTER TABLE goam_login_attempts RENAME COLUMN email TO username")
    print(f"Migrated {len(rows)} accounts. Login attempts were cleared.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mapping", type=Path, required=True, help="Private JSON username mapping")
    args = parser.parse_args()
    migrate_usernames(args.mapping)
