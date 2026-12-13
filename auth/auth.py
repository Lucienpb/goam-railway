import logging
import re
from datetime import datetime, timezone

import bcrypt
from psycopg.types.json import Jsonb

from auth.email import EmailDeliveryError, email_notifications_enabled, send_email
from utils.storage import connect, read_document

logger = logging.getLogger(__name__)


def normalize_email(email):
    return email.strip().lower()


def valid_email(email):
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email))


def validate_password(password):
    if len(password) < 8 or len(password.encode("utf-8")) > 72:
        raise ValueError("Password must be at least 8 characters and at most 72 UTF-8 bytes.")


def _insert_user(email, user):
    with connect() as conn:
        result = conn.execute(
            "INSERT INTO goam_users (email, data) VALUES (%s, %s) "
            "ON CONFLICT DO NOTHING RETURNING email", (email, Jsonb(user))
        ).fetchone()
        if result is None:
            raise ValueError("An account with this email already exists.")


def _verified_admin_emails():
    with connect() as conn:
        rows = conn.execute(
            "SELECT email FROM goam_users "
            "WHERE data->>'role' = 'admin' AND data->>'verified' = 'true'"
        ).fetchall()
    return [row[0] for row in rows]


def _send_notification(recipients, subject, body, notification_name):
    try:
        send_email(recipients, subject, body)
    except EmailDeliveryError as exc:
        logger.warning("Could not send %s email notification: %s", notification_name, exc)
        return f"{notification_name} email could not be sent: {exc}"
    return None


def get_user(email):
    with connect() as conn:
        row = conn.execute(
            "SELECT data FROM goam_users WHERE email = %s",
            (normalize_email(email),),
        ).fetchone()
    return row[0] if row else None


def list_users():
    with connect() as conn:
        return dict(conn.execute("SELECT email, data FROM goam_users ORDER BY email").fetchall())


def update_user(email, update):
    email = normalize_email(email)
    with connect() as conn:
        row = conn.execute(
            "SELECT data FROM goam_users WHERE email = %s FOR UPDATE", (email,)
        ).fetchone()
        if row is None:
            raise ValueError("User not found")
        user = row[0]
        update(user)
        user["updated_at"] = datetime.now(timezone.utc).isoformat()
        conn.execute("UPDATE goam_users SET data = %s WHERE email = %s", (Jsonb(user), email))


def verify_user(email):
    email = normalize_email(email)
    with connect() as conn:
        row = conn.execute(
            "SELECT data FROM goam_users WHERE email = %s FOR UPDATE", (email,)
        ).fetchone()
        if row is None:
            raise ValueError("User not found.")
        user = row[0]
        hna_number = (user.get("hna_number") or "").strip()
        if hna_number:
            # Serialize approvals for the same number so concurrent checks cannot both pass.
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 1))",
                (hna_number,),
            )
            duplicate = conn.execute(
                "SELECT 1 FROM goam_users "
                "WHERE email <> %s AND data->>'verified' = 'true' "
                "AND NULLIF(BTRIM(data->>'hna_number'), '') = %s LIMIT 1",
                (email, hna_number),
            ).fetchone()
            if duplicate:
                raise ValueError(
                    "This HNA number is already assigned to another approved account."
                )
        user["verified"] = True
        user["updated_at"] = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "UPDATE goam_users SET data = %s WHERE email = %s", (Jsonb(user), email)
        )
    if not email_notifications_enabled():
        return []
    warning = _send_notification(
        email,
        "Your GOAM account has been approved",
        f"Hello {user.get('name') or email},\n\n"
        "An administrator has approved your GOAM account. You can now sign in.",
        "Account approval",
    )
    return [warning] if warning else []


def create_user(email, password, role):
    email = normalize_email(email)
    if not valid_email(email) or role not in ("admin", "member"):
        raise ValueError("Provide a valid email and role.")
    validate_password(password)
    user = {
        "password_hash": bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode(),
        "role": role,
        "verified": True,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _insert_user(email, user)


def register_user(name, email, password, hna_number=""):
    name = name.strip()
    email = normalize_email(email)
    hna_number = (hna_number or "").strip()
    if not name or len(name) > 120 or any(ord(char) < 32 for char in name):
        raise ValueError("Enter a name between 1 and 120 characters.")
    if not valid_email(email):
        raise ValueError("Enter a valid email address.")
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
    notifications_enabled = email_notifications_enabled()
    admin_emails = _verified_admin_emails() if notifications_enabled else []
    _insert_user(email, user)
    if not notifications_enabled:
        return []
    warnings = []
    warning = _send_notification(
        email,
        "GOAM registration received",
        f"Hello {name},\n\n"
        "We received your GOAM registration. An administrator must approve your "
        "account before you can sign in.",
        "Registration confirmation",
    )
    if warning:
        warnings.append(warning)
    if admin_emails:
        for admin_email in admin_emails:
            warning = _send_notification(
                admin_email,
                "New GOAM registration",
                f"A new GOAM registration is awaiting approval.\n\n"
                f"Name: {name}\nEmail: {email}\n\n"
                "Sign in to GOAM and review it in User Management.",
                "New registration alert",
            )
            if warning:
                warnings.append(warning)
    else:
        warnings.append("No verified admin account is available for registration alerts.")
    return warnings


def delete_user(email):
    with connect() as conn:
        conn.execute("DELETE FROM goam_users WHERE email = %s", (normalize_email(email),))
        conn.execute("DELETE FROM goam_login_attempts WHERE email = %s", (normalize_email(email),))


def verify_password(password, password_hash):
    try:
        return bcrypt.checkpw(password.encode(), password_hash.encode())
    except (ValueError, TypeError):
        return False


def authenticate(email, password):
    email = normalize_email(email)
    with connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (email,))
        attempt = conn.execute(
            "SELECT failed, last_fail > now() - interval '5 minutes' "
            "FROM goam_login_attempts WHERE email = %s", (email,)
        ).fetchone()
        if attempt and attempt[0] >= 5 and attempt[1]:
            return None, "Too many failed attempts. Try again after five minutes."
        row = conn.execute("SELECT data FROM goam_users WHERE email = %s", (email,)).fetchone()
        user = row[0] if row else None
        if not user or not user.get("verified") or not verify_password(password, user.get("password_hash", "")):
            conn.execute(
                "INSERT INTO goam_login_attempts (email, failed, last_fail) VALUES (%s, 1, now()) "
                "ON CONFLICT (email) DO UPDATE SET failed = CASE "
                "WHEN goam_login_attempts.last_fail <= now() - interval '5 minutes' THEN 1 "
                "ELSE goam_login_attempts.failed + 1 END, last_fail = now()", (email,)
            )
            return None, "Invalid credentials or account not verified."
        conn.execute("DELETE FROM goam_login_attempts WHERE email = %s", (email,))
        return user, None


def change_password(email, old_password, new_password):
    validate_password(new_password)

    def change(user):
        if not verify_password(old_password, user.get("password_hash", "")):
            raise ValueError("Current password is incorrect.")
        user["password_hash"] = bcrypt.hashpw(new_password.encode(), bcrypt.gensalt(rounds=12)).decode()

    update_user(email, change)


def reset_password(email, new_password):
    validate_password(new_password)
    hashed = bcrypt.hashpw(new_password.encode(), bcrypt.gensalt(rounds=12)).decode()
    update_user(email, lambda user: user.update(password_hash=hashed))


def get_player_name(email, user):
    if user.get("name"):
        return user["name"]
    players, _ = read_document("data/players.json")
    email = normalize_email(email)
    for player in players or []:
        if normalize_email(player.get("email", "")) == email:
            return player.get("name")
    prefix = email.split("@")[0]
    for player in players or []:
        name = player.get("name", "")
        aliases = name.lower().split() + [
            str(player.get(f"Nick{i}") or "").strip().lower() for i in range(1, 5)
        ]
        if any(alias and (prefix.startswith(alias) or alias.startswith(prefix)) for alias in aliases):
            return name
    return None


def get_photo(email):
    with connect() as conn:
        row = conn.execute("SELECT photo FROM goam_users WHERE email = %s", (normalize_email(email),)).fetchone()
    return bytes(row[0]) if row and row[0] is not None else None


def save_photo(email, photo):
    with connect() as conn:
        result = conn.execute(
            "UPDATE goam_users SET photo = %s WHERE email = %s RETURNING email",
            (photo, normalize_email(email)),
        ).fetchone()
        if result is None:
            raise ValueError("User not found.")
