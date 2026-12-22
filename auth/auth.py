import hashlib
import hmac
import re
import secrets
from datetime import datetime, timezone

import bcrypt
from psycopg.types.json import Jsonb

from utils.storage import connect


def normalize_username(username):
    return username.strip().lower()


def valid_username(username):
    return len(username) <= 120 and bool(re.fullmatch(
        r"[^\W\d_]+(?:[-'][^\W\d_]+)*(?:\.[^\W\d_]+(?:[-'][^\W\d_]+)*)+[0-9]*",
        username.replace("i\u0307", "i"), re.UNICODE,
    ))


def validate_password(password):
    if len(password) < 8 or len(password.encode("utf-8")) > 72:
        raise ValueError("Password must be at least 8 characters and at most 72 UTF-8 bytes.")


def _insert_user(username, user):
    username = username.strip()
    if not valid_username(username) or not valid_username(normalize_username(username)):
        raise ValueError("Username must use the format Name.Surname.")
    base = re.sub(r"[0-9]+$", "", username)
    suffix = username[len(base):]
    number = int(suffix) if suffix else 1
    candidate = username
    with connect() as conn:
        while number <= 10000:
            if len(candidate) > 120 or len(normalize_username(candidate)) > 120:
                raise ValueError("Username is too long to add a unique suffix.")
            user["username_display"] = candidate
            result = conn.execute(
                "INSERT INTO goam_users (username, data) VALUES (%s, %s) "
                "ON CONFLICT DO NOTHING RETURNING username",
                (normalize_username(candidate), Jsonb(user)),
            ).fetchone()
            if result is not None:
                return candidate
            number += 1
            candidate = base + str(number)
    raise ValueError("Could not allocate a unique username.")


def get_user(username):
    with connect() as conn:
        row = conn.execute(
            "SELECT data FROM goam_users WHERE username = %s",
            (normalize_username(username),),
        ).fetchone()
    return row[0] if row else None


def list_users():
    with connect() as conn:
        return dict(conn.execute(
            "SELECT username, data FROM goam_users ORDER BY username"
        ).fetchall())


def update_user(username, update):
    username = normalize_username(username)
    with connect() as conn:
        row = conn.execute(
            "SELECT data FROM goam_users WHERE username = %s FOR UPDATE", (username,)
        ).fetchone()
        if row is None:
            raise ValueError("User not found")
        user = row[0]
        old_role = user.get("role")
        update(user)
        if user.get("role") != old_role:
            user.pop("recovery_code_hash", None)
        user["updated_at"] = datetime.now(timezone.utc).isoformat()
        conn.execute("UPDATE goam_users SET data = %s WHERE username = %s", (Jsonb(user), username))


def verify_user(username):
    username = normalize_username(username)
    with connect() as conn:
        row = conn.execute(
            "SELECT data FROM goam_users WHERE username = %s FOR UPDATE", (username,)
        ).fetchone()
        if row is None:
            raise ValueError("User not found.")
        user = row[0]
        hna_number = (user.get("hna_number") or "").strip()
        if hna_number:
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 1))",
                (hna_number,),
            )
            duplicate = conn.execute(
                "SELECT 1 FROM goam_users "
                "WHERE username <> %s AND data->>'verified' = 'true' "
                "AND NULLIF(BTRIM(data->>'hna_number'), '') = %s LIMIT 1",
                (username, hna_number),
            ).fetchone()
            if duplicate:
                raise ValueError(
                    "This HNA number is already assigned to another approved account."
                )
        user["verified"] = True
        user["updated_at"] = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "UPDATE goam_users SET data = %s WHERE username = %s", (Jsonb(user), username)
        )


def create_user(name, username, password, role):
    name = name.strip()
    if not name or len(name) > 120 or any(ord(char) < 32 for char in name):
        raise ValueError("Enter a name between 1 and 120 characters.")
    if role not in ("admin", "member"):
        raise ValueError("Provide a valid role.")
    validate_password(password)
    user = {
        "name": name,
        "password_hash": bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode(),
        "role": role,
        "verified": True,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    return _insert_user(username, user)


def username_from_name(name):
    parts = name.split(" ")
    if (len(name) > 120 or len(parts) < 2 or any(
        not all(segment.isalpha() for segment in part.split("-")) for part in parts
    )):
        raise ValueError(
            "Enter at least a name and surname using letters and hyphens, "
            "with one space between names."
        )
    return name.replace(" ", ".")


def register_user(name, password, hna_number=""):
    username = username_from_name(name)
    hna_number = (hna_number or "").strip()
    if len(hna_number) > 32 or any(ord(char) < 32 for char in hna_number):
        raise ValueError("Enter a valid HNA membership number of at most 32 characters.")
    validate_password(password)
    user = {
        "name": name,
        "hna_number": hna_number,
        "password_hash": bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode(),
        "role": "member",
        "verified": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    return _insert_user(username, user)


def delete_user(username):
    username = normalize_username(username)
    with connect() as conn:
        conn.execute("DELETE FROM goam_users WHERE username = %s", (username,))
        conn.execute("DELETE FROM goam_login_attempts WHERE username = %s", (username,))


def verify_password(password, password_hash):
    try:
        return bcrypt.checkpw(password.encode(), password_hash.encode())
    except (ValueError, TypeError):
        return False


def authenticate(username, password):
    username = normalize_username(username)
    if not valid_username(username):
        return None, "Invalid credentials or account not verified."
    with connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (username,))
        attempt = conn.execute(
            "SELECT failed, last_fail > now() - interval '5 minutes' "
            "FROM goam_login_attempts WHERE username = %s", (username,)
        ).fetchone()
        if attempt and attempt[0] >= 5 and attempt[1]:
            return None, "Too many failed attempts. Try again after five minutes."
        row = conn.execute("SELECT data FROM goam_users WHERE username = %s", (username,)).fetchone()
        user = row[0] if row else None
        if not user or not user.get("verified") or not verify_password(password, user.get("password_hash", "")):
            conn.execute(
                "INSERT INTO goam_login_attempts (username, failed, last_fail) VALUES (%s, 1, now()) "
                "ON CONFLICT (username) DO UPDATE SET failed = CASE "
                "WHEN goam_login_attempts.last_fail <= now() - interval '5 minutes' THEN 1 "
                "ELSE goam_login_attempts.failed + 1 END, last_fail = now()", (username,)
            )
            return None, "Invalid credentials or account not verified."
        conn.execute("DELETE FROM goam_login_attempts WHERE username = %s", (username,))
        return user, None


def change_password(username, old_password, new_password):
    validate_password(new_password)

    def change(user):
        if not verify_password(old_password, user.get("password_hash", "")):
            raise ValueError("Current password is incorrect.")
        user["password_hash"] = bcrypt.hashpw(new_password.encode(), bcrypt.gensalt(rounds=12)).decode()
        user.pop("recovery_code_hash", None)

    update_user(username, change)


def reset_password(username, new_password):
    validate_password(new_password)
    hashed = bcrypt.hashpw(new_password.encode(), bcrypt.gensalt(rounds=12)).decode()

    def reset(user):
        user["password_hash"] = hashed
        user["credential_version"] = secrets.token_hex(16)
        user.pop("recovery_code_hash", None)

    update_user(username, reset)


def create_recovery_code(username, password):
    code = secrets.token_urlsafe(32)
    code_hash = hashlib.sha256(code.encode("ascii")).hexdigest()

    def save(user):
        if user.get("role") != "member" or not user.get("verified"):
            raise ValueError("Recovery codes are available only to approved members.")
        if not verify_password(password, user.get("password_hash", "")):
            raise ValueError("Current password is incorrect.")
        user["recovery_code_hash"] = code_hash

    update_user(username, save)
    return code


def recover_password(username, code, new_password):
    validate_password(new_password)
    username = normalize_username(username)
    code = code.strip()
    error = "Invalid recovery details or recovery unavailable. Contact an administrator."
    if not valid_username(username) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", code):
        raise ValueError(error)
    code_hash = hashlib.sha256(code.encode("ascii")).hexdigest()
    with connect() as conn:
        row = conn.execute(
            "SELECT data FROM goam_users WHERE username = %s FOR UPDATE", (username,)
        ).fetchone()
        user = row[0] if row else None
        saved_hash = user.get("recovery_code_hash", "") if user else ""
        if (not user or user.get("role") != "member" or not user.get("verified")
                or not isinstance(saved_hash, str)
                or not re.fullmatch(r"[0-9a-f]{64}", saved_hash)
                or not hmac.compare_digest(saved_hash, code_hash)):
            raise ValueError(error)
        user["password_hash"] = bcrypt.hashpw(new_password.encode(), bcrypt.gensalt(rounds=12)).decode()
        user["credential_version"] = secrets.token_hex(16)
        user.pop("recovery_code_hash", None)
        user["updated_at"] = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "UPDATE goam_users SET data = %s WHERE username = %s", (Jsonb(user), username)
        )
        conn.execute("DELETE FROM goam_login_attempts WHERE username = %s", (username,))


def get_player_name(username, user):
    return user.get("name")


def get_photo(username):
    with connect() as conn:
        row = conn.execute(
            "SELECT photo FROM goam_users WHERE username = %s", (normalize_username(username),)
        ).fetchone()
    return bytes(row[0]) if row and row[0] is not None else None


def save_photo(username, photo):
    with connect() as conn:
        result = conn.execute(
            "UPDATE goam_users SET photo = %s WHERE username = %s RETURNING username",
            (photo, normalize_username(username)),
        ).fetchone()
        if result is None:
            raise ValueError("User not found.")
