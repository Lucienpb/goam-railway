"""PostgreSQL storage for the Railway deployment."""

import os
from pathlib import PurePath

import psycopg
from psycopg.types.json import Jsonb


class ConcurrentUpdateError(RuntimeError):
    pass


def connect():
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is required. Connect a PostgreSQL service.")
    return psycopg.connect(url, connect_timeout=10)


def initialize():
    with connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS goam_documents (
                name TEXT PRIMARY KEY,
                data JSONB NOT NULL,
                version BIGINT NOT NULL DEFAULT 1
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS goam_users (
                email TEXT PRIMARY KEY,
                data JSONB NOT NULL,
                photo BYTEA
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS goam_login_attempts (
                email TEXT PRIMARY KEY,
                failed INTEGER NOT NULL,
                last_fail TIMESTAMPTZ NOT NULL
            )
        """)


def document_name(path):
    name = str(path).replace("\\", "/")
    if not name.startswith("data/") or len(PurePath(name).parts) != 2:
        raise ValueError(f"Invalid document path: {path}")
    return name


def read_document(path):
    with connect() as conn:
        row = conn.execute(
            "SELECT data, version FROM goam_documents WHERE name = %s",
            (document_name(path),),
        ).fetchone()
    return row if row else (None, None)


def write_document(path, data, expected_version):
    name = document_name(path)
    with connect() as conn:
        if expected_version is None:
            row = conn.execute(
                "INSERT INTO goam_documents (name, data) VALUES (%s, %s) "
                "ON CONFLICT DO NOTHING RETURNING version",
                (name, Jsonb(data)),
            ).fetchone()
        else:
            row = conn.execute(
                "UPDATE goam_documents SET data = %s, version = version + 1 "
                "WHERE name = %s AND version = %s RETURNING version",
                (Jsonb(data), name, expected_version),
            ).fetchone()
        if row is None:
            raise ConcurrentUpdateError(
                f"{name} changed since it was loaded. Reload and retry."
            )
        return row[0]


def save_versioned(path, data, sha=None, message=None):
    return write_document(path, data, sha)


def update_document(path, update, default):
    """Apply a read-modify-write operation under a row lock."""
    name = document_name(path)
    with connect() as conn:
        conn.execute(
            "INSERT INTO goam_documents (name, data) VALUES (%s, %s) "
            "ON CONFLICT DO NOTHING",
            (name, Jsonb(default)),
        )
        data = conn.execute(
            "SELECT data FROM goam_documents WHERE name = %s FOR UPDATE",
            (name,),
        ).fetchone()[0]
        result = update(data)
        conn.execute(
            "UPDATE goam_documents SET data = %s, version = version + 1 WHERE name = %s",
            (Jsonb(result), name),
        )
        return result
