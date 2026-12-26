"""Stryk! — Real-time Cricket Scoring Server with Umpire-Only Access & Secure Device Handoff.

Run directly with Python 3.10+:
    python3 server.py [--host 0.0.0.0] [--port 8080] [--db stryk.db]
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import http.cookies
import json
import mimetypes
import os
import queue
import re
import secrets
import socket
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from engine import build_summary, normalize_name, replay_match, validate_event
from ocr_players import extract_players_from_image, tesseract_available
from pdf_report import build_match_pdf, build_scorecard_filename
from qr import qr_svg

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DEFAULT_DB_PATH = BASE_DIR / "stryk.db"

MATCH_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{6,32}$")
PIN_RE = re.compile(r"^[0-9]{4,8}$")
USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]{3,32}$")
AUTH_COOKIE_NAME = "stryk_auth"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    return datetime.fromisoformat(ts)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def hash_pin(pin: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, 150_000)
    return f"pbkdf2_sha256$150000${salt.hex()}${dk.hex()}"


def verify_pin(pin: str, stored: str) -> bool:
    try:
        algo, iters_s, salt_hex, dk_hex = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        iters = int(iters_s)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
        actual = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, iters)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def generate_match_code(conn: sqlite3.Connection) -> str:
    for _ in range(30):
        digits = f"{secrets.randbelow(9000) + 1000}"
        code = f"STRYK-{digits}"
        row = conn.execute("SELECT 1 FROM matches WHERE match_code = ?", (code,)).fetchone()
        if not row:
            return code
    return f"STRYK-{secrets.token_hex(3).upper()}"


def detect_lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.2)
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return None


def guess_device_label(user_agent: str) -> str:
    ua = (user_agent or "").lower()
    if "iphone" in ua:
        return "iPhone"
    if "ipad" in ua:
        return "iPad"
    if "android" in ua:
        return "Android device"
    if "mac os" in ua or "macintosh" in ua:
        return "Mac"
    if "windows" in ua:
        return "Windows PC"
    if "linux" in ua:
        return "Linux device"
    return "Umpire device"


class EventHub:
    """In-memory pub/sub hub for real-time Server-Sent Events per match."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: dict[str, list[queue.Queue[dict[str, Any]]]] = {}

    def subscribe(self, match_id: str) -> queue.Queue[dict[str, Any]]:
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=32)
        with self._lock:
            self._subscribers.setdefault(match_id, []).append(q)
        return q

    def unsubscribe(self, match_id: str, q: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            subs = self._subscribers.get(match_id)
            if subs and q in subs:
                subs.remove(q)
                if not subs:
                    self._subscribers.pop(match_id, None)

    def publish(self, match_id: str, event_name: str, data: dict[str, Any]) -> None:
        msg = {"event": event_name, "data": data}
        with self._lock:
            subs = list(self._subscribers.get(match_id, []))
        for q in subs:
            try:
                q.put_nowait(msg)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(msg)
                except Exception:
                    pass


class StrykStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._lock = threading.RLock()
        self._init_db()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self.connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS matches (
                        id TEXT PRIMARY KEY,
                        match_code TEXT UNIQUE NOT NULL,
                        title TEXT NOT NULL,
                        venue TEXT NOT NULL DEFAULT '',
                        team_a TEXT NOT NULL,
                        team_b TEXT NOT NULL,
                        overs INTEGER NOT NULL,
                        players_per_side INTEGER NOT NULL DEFAULT 11,
                        toss_winner TEXT NOT NULL,
                        toss_decision TEXT NOT NULL,
                        squad_a TEXT NOT NULL DEFAULT '[]',
                        squad_b TEXT NOT NULL DEFAULT '[]',
                        impact_subs_a TEXT NOT NULL DEFAULT '[]',
                        impact_subs_b TEXT NOT NULL DEFAULT '[]',
                        umpire_pin_hash TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS match_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        match_id TEXT NOT NULL,
                        seq INTEGER NOT NULL,
                        event_type TEXT NOT NULL,
                        payload TEXT NOT NULL,
                        created_by_session TEXT,
                        created_at TEXT NOT NULL,
                        UNIQUE(match_id, seq),
                        FOREIGN KEY(match_id) REFERENCES matches(id) ON DELETE CASCADE
                    );

                    CREATE INDEX IF NOT EXISTS idx_events_match_seq
                        ON match_events(match_id, seq);

                    CREATE TABLE IF NOT EXISTS umpire_sessions (
                        id TEXT PRIMARY KEY,
                        match_id TEXT NOT NULL,
                        token_hash TEXT UNIQUE NOT NULL,
                        device_label TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        last_seen_at TEXT NOT NULL,
                        revoked_at TEXT,
                        revoked_reason TEXT,
                        FOREIGN KEY(match_id) REFERENCES matches(id) ON DELETE CASCADE
                    );

                    CREATE INDEX IF NOT EXISTS idx_sessions_match
                        ON umpire_sessions(match_id);

                    CREATE TABLE IF NOT EXISTS handoff_links (
                        id TEXT PRIMARY KEY,
                        match_id TEXT NOT NULL,
                        token_hash TEXT UNIQUE NOT NULL,
                        mode TEXT NOT NULL,
                        label TEXT NOT NULL DEFAULT '',
                        expires_at TEXT,
                        created_by_session TEXT,
                        created_at TEXT NOT NULL,
                        used_at TEXT,
                        used_by_session TEXT,
                        revoked_at TEXT,
                        FOREIGN KEY(match_id) REFERENCES matches(id) ON DELETE CASCADE
                    );

                    CREATE INDEX IF NOT EXISTS idx_handoff_match
                        ON handoff_links(match_id);

                    CREATE TABLE IF NOT EXISTS users (
                        id TEXT PRIMARY KEY,
                        username TEXT UNIQUE NOT NULL,
                        display_name TEXT NOT NULL,
                        password_hash TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS user_sessions (
                        id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        token_hash TEXT UNIQUE NOT NULL,
                        device_label TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        last_seen_at TEXT NOT NULL,
                        revoked_at TEXT,
                        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                    );

                    CREATE INDEX IF NOT EXISTS idx_user_sessions_user
                        ON user_sessions(user_id);
                    """
                )
                # Lightweight migration for existing databases
                existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(matches)").fetchall()}
                if "impact_subs_a" not in existing_cols:
                    conn.execute("ALTER TABLE matches ADD COLUMN impact_subs_a TEXT NOT NULL DEFAULT '[]'")
                if "impact_subs_b" not in existing_cols:
                    conn.execute("ALTER TABLE matches ADD COLUMN impact_subs_b TEXT NOT NULL DEFAULT '[]'")
                if "owner_user_id" not in existing_cols:
                    conn.execute("ALTER TABLE matches ADD COLUMN owner_user_id TEXT")
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_matches_owner ON matches(owner_user_id, updated_at DESC)"
                )
            finally:
                conn.close()

    def _row_to_match_meta(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "match_code": row["match_code"],
            "title": row["title"],
            "venue": row["venue"],
            "team_a": row["team_a"],
            "team_b": row["team_b"],
            "overs": row["overs"],
            "players_per_side": row["players_per_side"],
            "toss_winner": row["toss_winner"],
            "toss_decision": row["toss_decision"],
            "squad_a": json.loads(row["squad_a"] or "[]"),
            "squad_b": json.loads(row["squad_b"] or "[]"),
            "impact_subs_a": json.loads(row["impact_subs_a"] or "[]") if "impact_subs_a" in row.keys() else [],
            "impact_subs_b": json.loads(row["impact_subs_b"] or "[]") if "impact_subs_b" in row.keys() else [],
            "owner_user_id": row["owner_user_id"] if "owner_user_id" in row.keys() else None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _load_events(self, conn: sqlite3.Connection, match_id: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT seq, event_type, payload, created_by_session, created_at "
            "FROM match_events WHERE match_id = ? ORDER BY seq ASC",
            (match_id,),
        ).fetchall()
        return [
            {
                "seq": r["seq"],
                "event_type": r["event_type"],
                "payload": json.loads(r["payload"] or "{}"),
                "created_by_session": r["created_by_session"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def _mint_session(
        self,
        conn: sqlite3.Connection,
        match_id: str,
        device_label: str,
    ) -> tuple[dict[str, Any], str]:
        now = utc_now_iso()
        session_id = f"s_{secrets.token_urlsafe(9)}"
        raw_token = secrets.token_urlsafe(32)
        conn.execute(
            """
            INSERT INTO umpire_sessions
                (id, match_id, token_hash, device_label, created_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (session_id, match_id, hash_token(raw_token), device_label[:64], now, now),
        )
        return {
            "id": session_id,
            "match_id": match_id,
            "device_label": device_label[:64],
            "created_at": now,
            "last_seen_at": now,
        }, raw_token

    def get_active_session(self, match_id: str, raw_token: str | None) -> dict[str, Any] | None:
        if not raw_token:
            return None
        th = hash_token(raw_token)
        conn = self.connect()
        try:
            row = conn.execute(
                """
                SELECT id, match_id, device_label, created_at, last_seen_at
                FROM umpire_sessions
                WHERE token_hash = ? AND match_id = ? AND revoked_at IS NULL
                """,
                (th, match_id),
            ).fetchone()
            if not row:
                return None
            now = utc_now_iso()
            conn.execute(
                "UPDATE umpire_sessions SET last_seen_at = ? WHERE id = ?",
                (now, row["id"]),
            )
            return dict(row)
        finally:
            conn.close()

    def count_active_sessions(self, match_id: str) -> int:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM umpire_sessions WHERE match_id = ? AND revoked_at IS NULL",
                (match_id,),
            ).fetchone()
            return int(row["cnt"]) if row else 0
        finally:
            conn.close()

    def get_revoked_reason(self, match_id: str, raw_token: str | None) -> str | None:
        if not raw_token:
            return None
        th = hash_token(raw_token)
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT revoked_reason FROM umpire_sessions WHERE token_hash = ? AND match_id = ? AND revoked_at IS NOT NULL",
                (th, match_id),
            ).fetchone()
            return row["revoked_reason"] if row else None
        finally:
            conn.close()

    # --- Accounts & User Sessions ---
    def _mint_user_session(
        self,
        conn: sqlite3.Connection,
        user_id: str,
        device_label: str,
    ) -> str:
        now = utc_now_iso()
        session_id = f"us_{secrets.token_urlsafe(9)}"
        raw_token = secrets.token_urlsafe(32)
        conn.execute(
            """
            INSERT INTO user_sessions
                (id, user_id, token_hash, device_label, created_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (session_id, user_id, hash_token(raw_token), device_label[:64], now, now),
        )
        return raw_token

    def signup_user(
        self,
        username: str,
        password: str,
        display_name: str = "",
        device_label: str = "",
    ) -> tuple[dict[str, Any], str]:
        raw_user = (username or "").strip()
        if not USERNAME_RE.match(raw_user):
            raise ValueError("Username must be 3 to 32 characters (letters, numbers, '.', '_', '-').")
        uname = raw_user.lower()
        pwd = str(password or "")
        if len(pwd) < 6:
            raise ValueError("Password must be at least 6 characters.")
        dname = normalize_name(display_name, fallback=raw_user)[:48]
        user_id = f"u_{secrets.token_urlsafe(9)}"
        now = utc_now_iso()

        with self._lock:
            conn = self.connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                exists = conn.execute("SELECT 1 FROM users WHERE username = ?", (uname,)).fetchone()
                if exists:
                    conn.execute("ROLLBACK")
                    raise ValueError("That username is already taken. Try another or sign in.")
                conn.execute(
                    """
                    INSERT INTO users (id, username, display_name, password_hash, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (user_id, uname, dname, hash_pin(pwd), now),
                )
                token = self._mint_user_session(conn, user_id, device_label)
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                conn.close()

        return {"id": user_id, "username": uname, "display_name": dname, "created_at": now}, token

    def login_user(
        self,
        username: str,
        password: str,
        device_label: str = "",
    ) -> tuple[dict[str, Any], str]:
        uname = (username or "").strip().lower()
        pwd = str(password or "")
        if not uname or not pwd:
            raise ValueError("Username and password are required.")

        with self._lock:
            conn = self.connect()
            try:
                row = conn.execute(
                    "SELECT id, username, display_name, password_hash, created_at FROM users WHERE username = ?",
                    (uname,),
                ).fetchone()
                if not row or not verify_pin(pwd, row["password_hash"]):
                    raise PermissionError("Invalid username or password.")
                token = self._mint_user_session(conn, row["id"], device_label)
                user = {
                    "id": row["id"],
                    "username": row["username"],
                    "display_name": row["display_name"],
                    "created_at": row["created_at"],
                }
            finally:
                conn.close()
        return user, token

    def get_user_by_token(self, raw_token: str | None) -> dict[str, Any] | None:
        if not raw_token:
            return None
        th = hash_token(raw_token)
        conn = self.connect()
        try:
            row = conn.execute(
                """
                SELECT u.id, u.username, u.display_name, u.created_at, s.id AS session_id
                FROM user_sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ? AND s.revoked_at IS NULL
                """,
                (th,),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE user_sessions SET last_seen_at = ? WHERE id = ?",
                (utc_now_iso(), row["session_id"]),
            )
            return {
                "id": row["id"],
                "username": row["username"],
                "display_name": row["display_name"],
                "created_at": row["created_at"],
            }
        finally:
            conn.close()

    def revoke_user_token(self, raw_token: str | None) -> None:
        if not raw_token:
            return
        th = hash_token(raw_token)
        with self._lock:
            conn = self.connect()
            try:
                conn.execute(
                    "UPDATE user_sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                    (utc_now_iso(), th),
                )
            finally:
                conn.close()

    def get_match_owner(self, match_id: str) -> str | None:
        conn = self.connect()
        try:
            row = conn.execute("SELECT owner_user_id FROM matches WHERE id = ?", (match_id,)).fetchone()
            return row["owner_user_id"] if row else None
        finally:
            conn.close()

    def create_match(
        self,
        data: dict[str, Any],
        device_label: str,
        owner_user_id: str | None = None,
    ) -> tuple[dict[str, Any], str, str]:
        team_a = normalize_name(data.get("team_a", ""))
        team_b = normalize_name(data.get("team_b", ""))
        if not team_a or not team_b:
            raise ValueError("Both team names are required.")
        if team_a.lower() == team_b.lower():
            raise ValueError("Team names must be different.")

        overs = int(data.get("overs") or 20)
        if overs < 1 or overs > 100:
            raise ValueError("Overs must be between 1 and 100.")
        players_per_side = int(data.get("players_per_side") or 11)
        if players_per_side < 2 or players_per_side > 15:
            raise ValueError("Players per side must be between 2 and 15.")

        toss_winner = normalize_name(data.get("toss_winner", "")) or team_a
        if toss_winner not in {team_a, team_b}:
            toss_winner = team_a
        toss_decision = (data.get("toss_decision") or "bat").lower()
        if toss_decision not in {"bat", "bowl"}:
            toss_decision = "bat"

        pin = str(data.get("umpire_pin") or "").strip()
        if not PIN_RE.match(pin):
            raise ValueError("Umpire PIN must be 4 to 8 digits.")

        def _clean_squad(raw_list: Any) -> list[str]:
            seen: set[str] = set()
            result: list[str] = []
            for p in (raw_list or []):
                cleaned = normalize_name(p)
                if cleaned and cleaned.lower() not in seen:
                    seen.add(cleaned.lower())
                    result.append(cleaned)
            return result

        squad_a = _clean_squad(data.get("squad_a"))
        squad_b = _clean_squad(data.get("squad_b"))
        if len(squad_a) > players_per_side:
            raise ValueError(f"{team_a} cannot have more than {players_per_side} players (Players per Side limit).")
        if len(squad_b) > players_per_side:
            raise ValueError(f"{team_b} cannot have more than {players_per_side} players (Players per Side limit).")

        max_impact = max(0, 15 - players_per_side)
        xi_a_lower = {p.lower() for p in squad_a}
        xi_b_lower = {p.lower() for p in squad_b}
        impact_subs_a = [p for p in _clean_squad(data.get("impact_subs_a")) if p.lower() not in xi_a_lower]
        impact_subs_b = [p for p in _clean_squad(data.get("impact_subs_b")) if p.lower() not in xi_b_lower]
        if len(impact_subs_a) > max_impact:
            raise ValueError(f"{team_a} cannot have more than {max_impact} Impact Sub{'s' if max_impact != 1 else ''} (max 15-member squad).")
        if len(impact_subs_b) > max_impact:
            raise ValueError(f"{team_b} cannot have more than {max_impact} Impact Sub{'s' if max_impact != 1 else ''} (max 15-member squad).")

        venue = normalize_name(data.get("venue", ""))
        title = normalize_name(data.get("title", "")) or f"{team_a} vs {team_b}"

        striker = normalize_name(data.get("striker", ""))
        non_striker = normalize_name(data.get("non_striker", ""))
        bowler = normalize_name(data.get("bowler", ""))
        if striker and non_striker and striker.lower() == non_striker.lower():
            raise ValueError("Opening striker and non-striker must be different.")

        now = utc_now_iso()
        match_id = secrets.token_urlsafe(8).replace("-", "x").replace("_", "y")

        with self._lock:
            conn = self.connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                match_code = generate_match_code(conn)
                conn.execute(
                    """
                    INSERT INTO matches (
                        id, match_code, title, venue, team_a, team_b, overs,
                        players_per_side, toss_winner, toss_decision,
                        squad_a, squad_b, impact_subs_a, impact_subs_b,
                        owner_user_id, umpire_pin_hash, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        match_id,
                        match_code,
                        title,
                        venue,
                        team_a,
                        team_b,
                        overs,
                        players_per_side,
                        toss_winner,
                        toss_decision,
                        json.dumps(squad_a),
                        json.dumps(squad_b),
                        json.dumps(impact_subs_a),
                        json.dumps(impact_subs_b),
                        owner_user_id,
                        hash_pin(pin),
                        now,
                        now,
                    ),
                )
                session_meta, session_token = self._mint_session(conn, match_id, device_label)
                if striker and non_striker and bowler:
                    conn.execute(
                        """
                        INSERT INTO match_events (match_id, seq, event_type, payload, created_by_session, created_at)
                        VALUES (?, 1, 'start_innings', ?, ?, ?)
                        """,
                        (
                            match_id,
                            json.dumps(
                                {
                                    "striker": striker,
                                    "non_striker": non_striker,
                                    "bowler": bowler,
                                }
                            ),
                            session_meta["id"],
                            now,
                        ),
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

        state = self.get_match_state(match_id)
        assert state is not None
        return state, session_token, session_meta["id"]

    def create_demo_match(
        self,
        device_label: str,
        owner_user_id: str | None = None,
    ) -> tuple[dict[str, Any], str, str, str]:
        """Create a realistic mid-game T10 cricket match for immediate exploration."""
        demo_pin = "1234"
        state, session_token, session_id = self.create_match(
            {
                "title": "Demo Match — Evening T10 Cup",
                "venue": "Central Oval, Pitch 1",
                "team_a": "Royal Strikers",
                "team_b": "Coastal Kings",
                "overs": 10,
                "players_per_side": 11,
                "toss_winner": "Royal Strikers",
                "toss_decision": "bat",
                "umpire_pin": demo_pin,
                "squad_a": ["Aarav Mehta", "Rohan Iyer", "Kabir Nair", "Dev Patel", "Vikram Rao", "Siddharth Sen", "Nikhil Verma"],
                "squad_b": ["Liam Brooks", "Arjun Sharma", "Noah Reid", "Karan Gill", "Sam Carter", "Omar Malik", "Zain Ali"],
                "impact_subs_a": ["Harsh Kulkarni", "Yash Tiwari"],
                "impact_subs_b": ["Ritesh Bose", "Daniel Roy"],
                "striker": "Aarav Mehta",
                "non_striker": "Rohan Iyer",
                "bowler": "Liam Brooks",
            },
            device_label=device_label,
            owner_user_id=owner_user_id,
        )
        match_id = state["id"]
        scripted_balls = [
            # Over 1
            {"bat_runs": 1},
            {"bat_runs": 4},
            {"bat_runs": 0},
            {"extra_type": "wide", "extra_runs": 0},
            {"bat_runs": 2},
            {"bat_runs": 6},
            {"bat_runs": 1},
        ]
        for ball in scripted_balls:
            state = self.append_event(match_id, "ball", ball, session_id)
        state = self.append_event(match_id, "set_bowler", {"bowler": "Arjun Sharma"}, session_id)
        for ball in [
            {"bat_runs": 4},
            {"bat_runs": 0, "is_wicket": True, "wicket_kind": "caught", "fielder": "Noah Reid", "next_batter": "Kabir Nair"},
            {"bat_runs": 2},
        ]:
            state = self.append_event(match_id, "ball", ball, session_id)
        return state, session_token, session_id, demo_pin

    def list_matches(self, owner_user_id: str | None = None) -> list[dict[str, Any]]:
        if not owner_user_id:
            return []
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT * FROM matches WHERE owner_user_id = ? ORDER BY updated_at DESC LIMIT 60",
                (owner_user_id,),
            ).fetchall()
            summaries = []
            for r in rows:
                meta = self._row_to_match_meta(r)
                events = self._load_events(conn, meta["id"])
                state = replay_match(meta, events)
                summaries.append(build_summary(state))
            return summaries
        finally:
            conn.close()

    def get_match_state(self, match_id: str) -> dict[str, Any] | None:
        conn = self.connect()
        try:
            row = conn.execute("SELECT * FROM matches WHERE id = ?", (match_id,)).fetchone()
            if not row:
                return None
            meta = self._row_to_match_meta(row)
            events = self._load_events(conn, match_id)
            return replay_match(meta, events)
        finally:
            conn.close()

    def append_event(
        self,
        match_id: str,
        event_type: str,
        payload: dict[str, Any],
        session_id: str,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            conn = self.connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM matches WHERE id = ?", (match_id,)).fetchone()
                if not row:
                    raise LookupError("Match not found.")
                meta = self._row_to_match_meta(row)
                events = self._load_events(conn, match_id)
                current_state = replay_match(meta, events)
                current_seq = current_state["version"]

                if expected_version is not None and expected_version != current_seq:
                    conn.execute("ROLLBACK")
                    raise RuntimeError(f"CONFLICT:{current_seq}")

                err = validate_event(current_state, event_type, payload)
                if err:
                    conn.execute("ROLLBACK")
                    raise ValueError(err)

                new_seq = current_seq + 1
                now = utc_now_iso()
                conn.execute(
                    """
                    INSERT INTO match_events (match_id, seq, event_type, payload, created_by_session, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (match_id, new_seq, event_type, json.dumps(payload), session_id, now),
                )
                conn.execute("UPDATE matches SET updated_at = ? WHERE id = ?", (now, match_id))
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                conn.close()
        state = self.get_match_state(match_id)
        assert state is not None
        return state

    def undo_last_event(self, match_id: str, expected_version: int | None = None) -> dict[str, Any]:
        with self._lock:
            conn = self.connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT seq, event_type FROM match_events WHERE match_id = ? ORDER BY seq DESC LIMIT 1",
                    (match_id,),
                ).fetchone()
                if not row:
                    conn.execute("ROLLBACK")
                    raise ValueError("Nothing to undo yet.")
                if expected_version is not None and int(row["seq"]) != expected_version:
                    conn.execute("ROLLBACK")
                    raise RuntimeError(f"CONFLICT:{row['seq']}")
                conn.execute(
                    "DELETE FROM match_events WHERE match_id = ? AND seq = ?",
                    (match_id, row["seq"]),
                )
                now = utc_now_iso()
                conn.execute("UPDATE matches SET updated_at = ? WHERE id = ?", (now, match_id))
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                conn.close()
        state = self.get_match_state(match_id)
        assert state is not None
        return state

    def create_handoff_link(
        self,
        match_id: str,
        session_id: str,
        mode: str = "takeover",
        expires_minutes: int | None = 60,
        label: str = "",
    ) -> dict[str, Any]:
        if mode not in {"takeover", "shared"}:
            raise ValueError("Mode must be 'takeover' or 'shared'.")
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat(timespec="seconds")
        expires_at = None
        if expires_minutes is not None and expires_minutes > 0:
            expires_at = (now_dt + timedelta(minutes=int(expires_minutes))).isoformat(timespec="seconds")

        link_id = f"h_{secrets.token_urlsafe(8)}"
        raw_token = secrets.token_urlsafe(24)

        with self._lock:
            conn = self.connect()
            try:
                conn.execute(
                    """
                    INSERT INTO handoff_links
                        (id, match_id, token_hash, mode, label, expires_at, created_by_session, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        link_id,
                        match_id,
                        hash_token(raw_token),
                        mode,
                        normalize_name(label)[:48],
                        expires_at,
                        session_id,
                        now,
                    ),
                )
            finally:
                conn.close()

        return {
            "id": link_id,
            "token": raw_token,
            "mode": mode,
            "label": normalize_name(label)[:48],
            "expires_at": expires_at,
            "created_at": now,
        }

    def preview_handoff(self, raw_token: str) -> dict[str, Any]:
        """Inspect a handoff link without consuming it (safe against WhatsApp/chat prefetchers)."""
        th = hash_token(raw_token)
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM handoff_links WHERE token_hash = ?",
                (th,),
            ).fetchone()
            if not row:
                return {"valid": False, "reason": "This link is invalid or was removed."}
            if row["revoked_at"]:
                return {"valid": False, "reason": "This handoff link was revoked by the umpire."}
            exp = parse_iso(row["expires_at"])
            if exp and datetime.now(timezone.utc) > exp:
                return {"valid": False, "reason": "This handoff link has expired."}
            if row["mode"] == "takeover" and row["used_at"]:
                return {"valid": False, "reason": "This one-time transfer link has already been used."}

            mrow = conn.execute("SELECT * FROM matches WHERE id = ?", (row["match_id"],)).fetchone()
            if not mrow:
                return {"valid": False, "reason": "The match no longer exists."}
            meta = self._row_to_match_meta(mrow)
            events = self._load_events(conn, meta["id"])
            state = replay_match(meta, events)
            return {
                "valid": True,
                "mode": row["mode"],
                "label": row["label"],
                "expires_at": row["expires_at"],
                "match": build_summary(state),
            }
        finally:
            conn.close()

    def claim_handoff(
        self,
        raw_token: str,
        device_label: str,
    ) -> tuple[dict[str, Any], str, str, str, bool]:
        """Atomically claim a handoff link. Returns (state, session_token, session_id, mode, revoked_others)."""
        th = hash_token(raw_token)
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat(timespec="seconds")

        with self._lock:
            conn = self.connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT * FROM handoff_links WHERE token_hash = ?",
                    (th,),
                ).fetchone()
                if not row:
                    conn.execute("ROLLBACK")
                    raise ValueError("Invalid handoff link.")
                if row["revoked_at"]:
                    conn.execute("ROLLBACK")
                    raise ValueError("This handoff link was revoked.")
                exp = parse_iso(row["expires_at"])
                if exp and now_dt > exp:
                    conn.execute("ROLLBACK")
                    raise ValueError("This handoff link has expired.")
                if row["mode"] == "takeover" and row["used_at"]:
                    conn.execute("ROLLBACK")
                    raise ValueError("This one-time takeover link has already been used.")

                match_id = row["match_id"]
                mode = row["mode"]
                revoked_others = False

                session_meta, session_token = self._mint_session(conn, match_id, device_label)

                if mode == "takeover":
                    conn.execute(
                        """
                        UPDATE umpire_sessions
                        SET revoked_at = ?, revoked_reason = 'transferred'
                        WHERE match_id = ? AND id != ? AND revoked_at IS NULL
                        """,
                        (now, match_id, session_meta["id"]),
                    )
                    conn.execute(
                        """
                        UPDATE handoff_links
                        SET used_at = ?, used_by_session = ?
                        WHERE id = ?
                        """,
                        (now, session_meta["id"], row["id"]),
                    )
                    revoked_others = True
                else:
                    # Keep shared link reusable until expiry/revocation
                    conn.execute(
                        """
                        UPDATE handoff_links
                        SET used_at = ?, used_by_session = ?
                        WHERE id = ?
                        """,
                        (now, session_meta["id"], row["id"]),
                    )

                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                conn.close()

        state = self.get_match_state(match_id)
        assert state is not None
        return state, session_token, session_meta["id"], mode, revoked_others

    def pin_login(
        self,
        match_code: str,
        pin: str,
        device_label: str,
        takeover: bool = False,
    ) -> tuple[dict[str, Any], str, str, bool]:
        code = (match_code or "").strip().upper()
        pin = (pin or "").strip()
        if not code or not pin:
            raise ValueError("Match code and umpire PIN are required.")
        now = utc_now_iso()

        with self._lock:
            conn = self.connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT id, umpire_pin_hash FROM matches WHERE UPPER(match_code) = ? OR id = ?",
                    (code, match_code.strip()),
                ).fetchone()
                if not row or not verify_pin(pin, row["umpire_pin_hash"]):
                    conn.execute("ROLLBACK")
                    raise PermissionError("Invalid match code or umpire PIN.")

                match_id = row["id"]
                session_meta, session_token = self._mint_session(conn, match_id, device_label)
                if takeover:
                    conn.execute(
                        """
                        UPDATE umpire_sessions
                        SET revoked_at = ?, revoked_reason = 'transferred'
                        WHERE match_id = ? AND id != ? AND revoked_at IS NULL
                        """,
                        (now, match_id, session_meta["id"]),
                    )
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                conn.close()

        state = self.get_match_state(match_id)
        assert state is not None
        return state, session_token, session_meta["id"], takeover

    def list_access_info(self, match_id: str, current_session_id: str) -> dict[str, Any]:
        conn = self.connect()
        try:
            sessions = conn.execute(
                """
                SELECT id, device_label, created_at, last_seen_at
                FROM umpire_sessions
                WHERE match_id = ? AND revoked_at IS NULL
                ORDER BY last_seen_at DESC
                """,
                (match_id,),
            ).fetchall()
            links = conn.execute(
                """
                SELECT id, mode, label, expires_at, created_at, used_at, revoked_at
                FROM handoff_links
                WHERE match_id = ?
                ORDER BY created_at DESC
                LIMIT 20
                """,
                (match_id,),
            ).fetchall()
            now_dt = datetime.now(timezone.utc)
            link_list = []
            for ln in links:
                exp = parse_iso(ln["expires_at"])
                if ln["revoked_at"]:
                    status = "revoked"
                elif exp and now_dt > exp:
                    status = "expired"
                elif ln["mode"] == "takeover" and ln["used_at"]:
                    status = "used"
                else:
                    status = "active"
                link_list.append(
                    {
                        "id": ln["id"],
                        "mode": ln["mode"],
                        "label": ln["label"],
                        "expires_at": ln["expires_at"],
                        "created_at": ln["created_at"],
                        "used_at": ln["used_at"],
                        "status": status,
                    }
                )
            return {
                "sessions": [
                    {**dict(s), "is_current": s["id"] == current_session_id}
                    for s in sessions
                ],
                "handoff_links": link_list,
            }
        finally:
            conn.close()

    def revoke_session(self, match_id: str, target_session_id: str, reason: str = "revoked") -> bool:
        now = utc_now_iso()
        with self._lock:
            conn = self.connect()
            try:
                cur = conn.execute(
                    """
                    UPDATE umpire_sessions
                    SET revoked_at = ?, revoked_reason = ?
                    WHERE id = ? AND match_id = ? AND revoked_at IS NULL
                    """,
                    (now, reason, target_session_id, match_id),
                )
                return cur.rowcount > 0
            finally:
                conn.close()

    def revoke_handoff_link(self, match_id: str, link_id: str) -> bool:
        now = utc_now_iso()
        with self._lock:
            conn = self.connect()
            try:
                cur = conn.execute(
                    """
                    UPDATE handoff_links
                    SET revoked_at = ?
                    WHERE id = ? AND match_id = ? AND revoked_at IS NULL
                    """,
                    (now, link_id, match_id),
                )
                return cur.rowcount > 0
            finally:
                conn.close()

    def update_pin(self, match_id: str, new_pin: str) -> None:
        if not PIN_RE.match(new_pin):
            raise ValueError("PIN must be 4 to 8 digits.")
        with self._lock:
            conn = self.connect()
            try:
                conn.execute(
                    "UPDATE matches SET umpire_pin_hash = ?, updated_at = ? WHERE id = ?",
                    (hash_pin(new_pin), utc_now_iso(), match_id),
                )
            finally:
                conn.close()

    def delete_match(self, match_id: str) -> None:
        with self._lock:
            conn = self.connect()
            try:
                conn.execute("DELETE FROM matches WHERE id = ?", (match_id,))
            finally:
                conn.close()


class StrykServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], handler_cls: type[BaseHTTPRequestHandler], store: StrykStore, hub: EventHub) -> None:
        super().__init__(server_address, handler_cls)
        self.store = store
        self.hub = hub
        self.lan_ip = detect_lan_ip()


class StrykHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: StrykServer

    def log_message(self, format: str, *args: Any) -> None:
        # Suppress noisy routine static/SSE logs unless needed
        pass

    def _cookie_name(self, match_id: str) -> str:
        return f"stryk_u_{match_id}"

    def _extract_user_token(self) -> str | None:
        hdr = self.headers.get("X-User-Token")
        if hdr:
            return hdr.strip()
        raw_cookie = self.headers.get("Cookie")
        if raw_cookie:
            jar = http.cookies.SimpleCookie()
            try:
                jar.load(raw_cookie)
                morsel = jar.get(AUTH_COOKIE_NAME)
                if morsel and morsel.value:
                    return morsel.value
            except Exception:
                return None
        return None

    def _current_user(self) -> dict[str, Any] | None:
        return self.server.store.get_user_by_token(self._extract_user_token())

    def _require_user(self) -> dict[str, Any] | None:
        user = self._current_user()
        if user:
            return user
        self._send_json(
            HTTPStatus.UNAUTHORIZED,
            {
                "error": "Please sign in to create and manage your matches.",
                "code": "AUTH_REQUIRED",
            },
        )
        return None

    def _build_auth_cookie(self, token: str, clear: bool = False) -> str:
        if clear:
            return f"{AUTH_COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
        return f"{AUTH_COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000"

    def _extract_token(self, match_id: str) -> str | None:
        auth = self.headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            tok = auth[7:].strip()
            if tok:
                return tok
        hdr = self.headers.get("X-Umpire-Token")
        if hdr:
            return hdr.strip()
        raw_cookie = self.headers.get("Cookie")
        if raw_cookie:
            jar = http.cookies.SimpleCookie()
            try:
                jar.load(raw_cookie)
                morsel = jar.get(self._cookie_name(match_id))
                if morsel and morsel.value:
                    return morsel.value
            except Exception:
                return None
        return None

    def _build_set_cookie(self, match_id: str, token: str, clear: bool = False) -> str:
        name = self._cookie_name(match_id)
        if clear:
            return f"{name}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
        return f"{name}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800"

    def _public_origin(self) -> str:
        proto = self.headers.get("X-Forwarded-Proto") or "http"
        host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or f"127.0.0.1:{self.server.server_port}"
        return f"{proto}://{host}"

    def _add_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")

    def _send_json(
        self,
        status: int,
        payload: dict[str, Any],
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._add_security_headers()
        for k, v in extra_headers or []:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(
        self,
        status: int,
        content_type: str,
        body: bytes,
        cache: str = "no-cache",
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self._add_security_headers()
        for k, v in extra_headers or []:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self, max_bytes: int = 256_000) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > max_bytes:
            raise ValueError("Request body too large.")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _require_umpire(self, match_id: str) -> dict[str, Any] | None:
        tok = self._extract_token(match_id)
        sess = self.server.store.get_active_session(match_id, tok)
        if sess:
            return sess
        revoked_reason = self.server.store.get_revoked_reason(match_id, tok)
        if revoked_reason == "transferred":
            self._send_json(
                HTTPStatus.FORBIDDEN,
                {
                    "error": "Scoring control was transferred to another device.",
                    "code": "CONTROL_TRANSFERRED",
                },
            )
        else:
            self._send_json(
                HTTPStatus.UNAUTHORIZED,
                {
                    "error": "Umpire access required. Open a valid handoff link or unlock with the umpire PIN.",
                    "code": "UMPIRE_REQUIRED",
                },
            )
        return None

    def _broadcast_match_update(self, state: dict[str, Any], extra: dict[str, Any] | None = None) -> None:
        payload: dict[str, Any] = {
            "version": state["version"],
            "state": state,
            "active_device_count": self.server.store.count_active_sessions(state["id"]),
        }
        if extra:
            payload.update(extra)
        self.server.hub.publish(state["id"], "update", payload)

    def _enrich_for_client(self, state: dict[str, Any], session: dict[str, Any] | None, revoked_reason: str | None = None) -> dict[str, Any]:
        return {
            "match": state,
            "is_umpire": session is not None,
            "session": session,
            "revoked_reason": revoked_reason,
            "active_device_count": self.server.store.count_active_sessions(state["id"]),
            "public_url": f"{self._public_origin()}/match/{state['id']}",
        }

    # --- Routing ---
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        try:
            if path == "/api/info":
                origin = self._public_origin()
                lan_url = None
                if self.server.lan_ip:
                    lan_url = f"http://{self.server.lan_ip}:{self.server.server_port}"
                return self._send_json(
                    200,
                    {
                        "origin": origin,
                        "lan_url": lan_url,
                        "port": self.server.server_port,
                        "ocr_available": tesseract_available(),
                    },
                )

            if path == "/api/auth/me":
                return self._send_json(200, {"user": self._current_user()})

            if path == "/api/matches":
                user = self._current_user()
                matches = self.server.store.list_matches(owner_user_id=user["id"]) if user else []
                return self._send_json(200, {"matches": matches, "user": user})

            if path == "/api/handoff/preview":
                token = (qs.get("token") or [""])[0]
                if not token:
                    return self._send_json(400, {"valid": False, "reason": "Missing token."})
                return self._send_json(200, self.server.store.preview_handoff(token))

            # Match SSE stream
            m_stream = re.match(r"^/api/matches/([^/]+)/stream$", path)
            if m_stream:
                match_id = m_stream.group(1)
                if not MATCH_ID_RE.match(match_id):
                    return self._send_json(404, {"error": "Match not found."})
                return self._handle_sse(match_id)

            # Match access info (umpire only)
            m_sess = re.match(r"^/api/matches/([^/]+)/sessions$", path)
            if m_sess:
                match_id = m_sess.group(1)
                sess = self._require_umpire(match_id)
                if not sess:
                    return
                info = self.server.store.list_access_info(match_id, sess["id"])
                return self._send_json(200, info)

            # Match scorecard PDF download (publicly viewable like scoreboard)
            m_pdf = re.match(r"^/api/matches/([^/]+)/scorecard\.pdf$", path)
            if m_pdf:
                match_id = m_pdf.group(1)
                if not MATCH_ID_RE.match(match_id):
                    return self._send_json(404, {"error": "Match not found."})
                state = self.server.store.get_match_state(match_id)
                if not state:
                    return self._send_json(404, {"error": "Match not found."})
                pdf_bytes = build_match_pdf(state)
                filename = build_scorecard_filename(state)
                disposition = "inline" if (qs.get("inline") or [""])[0] == "1" else "attachment"
                return self._send_bytes(
                    200,
                    "application/pdf",
                    pdf_bytes,
                    cache="no-store",
                    extra_headers=[
                        ("Content-Disposition", f'{disposition}; filename="{filename}"'),
                    ],
                )

            # Match detail
            m_detail = re.match(r"^/api/matches/([^/]+)$", path)
            if m_detail:
                match_id = m_detail.group(1)
                if not MATCH_ID_RE.match(match_id):
                    return self._send_json(404, {"error": "Match not found."})
                state = self.server.store.get_match_state(match_id)
                if not state:
                    return self._send_json(404, {"error": "Match not found."})
                tok = self._extract_token(match_id)
                sess = self.server.store.get_active_session(match_id, tok)
                revoked = None if sess else self.server.store.get_revoked_reason(match_id, tok)
                return self._send_json(200, self._enrich_for_client(state, sess, revoked))

            # Static files
            if path.startswith("/static/"):
                rel = path[len("/static/"):]
                file_path = (STATIC_DIR / rel).resolve()
                if not str(file_path).startswith(str(STATIC_DIR.resolve())) or not file_path.is_file():
                    return self._send_json(404, {"error": "Not found"})
                mime, _ = mimetypes.guess_type(str(file_path))
                return self._send_bytes(200, mime or "application/octet-stream", file_path.read_bytes(), cache="no-cache")

            # SPA fallback for /, /match/<id>, /handoff/<token>, /new
            index_file = STATIC_DIR / "index.html"
            if index_file.is_file():
                return self._send_bytes(200, "text/html; charset=utf-8", index_file.read_bytes(), cache="no-cache")
            return self._send_json(404, {"error": "Frontend not built"})
        except Exception as exc:
            return self._send_json(500, {"error": str(exc)})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        max_body = 14_000_000 if path == "/api/ocr/players" else 256_000
        try:
            body = self._read_json(max_bytes=max_body)
        except ValueError as exc:
            return self._send_json(400, {"error": str(exc)})
        except Exception:
            return self._send_json(400, {"error": "Invalid JSON body."})

        device_label = normalize_name(body.get("device_label", "")) or guess_device_label(self.headers.get("User-Agent", ""))

        try:
            if path == "/api/auth/signup":
                user, tok = self.server.store.signup_user(
                    body.get("username") or "",
                    body.get("password") or "",
                    body.get("display_name") or "",
                    device_label=device_label,
                )
                cookie = self._build_auth_cookie(tok)
                return self._send_json(201, {"user": user}, extra_headers=[("Set-Cookie", cookie)])

            if path == "/api/auth/login":
                user, tok = self.server.store.login_user(
                    body.get("username") or "",
                    body.get("password") or "",
                    device_label=device_label,
                )
                cookie = self._build_auth_cookie(tok)
                return self._send_json(200, {"user": user}, extra_headers=[("Set-Cookie", cookie)])

            if path == "/api/auth/logout":
                self.server.store.revoke_user_token(self._extract_user_token())
                clear = self._build_auth_cookie("", clear=True)
                return self._send_json(200, {"ok": True}, extra_headers=[("Set-Cookie", clear)])

            if path == "/api/ocr/players":
                user = self._require_user()
                if not user:
                    return
                image_data = body.get("image") or ""
                result = extract_players_from_image(image_data)
                return self._send_json(200, result)

            if path == "/api/matches":
                user = self._require_user()
                if not user:
                    return
                state, sess_tok, sess_id = self.server.store.create_match(
                    body, device_label, owner_user_id=user["id"]
                )
                cookie = self._build_set_cookie(state["id"], sess_tok)
                resp = self._enrich_for_client(
                    state,
                    {"id": sess_id, "match_id": state["id"], "device_label": device_label},
                )
                return self._send_json(201, resp, extra_headers=[("Set-Cookie", cookie)])

            if path == "/api/matches/demo":
                user = self._require_user()
                if not user:
                    return
                state, sess_tok, sess_id, demo_pin = self.server.store.create_demo_match(
                    device_label, owner_user_id=user["id"]
                )
                cookie = self._build_set_cookie(state["id"], sess_tok)
                resp = self._enrich_for_client(
                    state,
                    {"id": sess_id, "match_id": state["id"], "device_label": device_label},
                )
                resp["demo_pin"] = demo_pin
                return self._send_json(201, resp, extra_headers=[("Set-Cookie", cookie)])

            if path == "/api/auth/pin-login":
                match_code = body.get("match_code") or ""
                pin = body.get("pin") or ""
                takeover = bool(body.get("takeover", False))
                state, sess_tok, sess_id, did_takeover = self.server.store.pin_login(
                    match_code, pin, device_label, takeover=takeover
                )
                cookie = self._build_set_cookie(state["id"], sess_tok)
                if did_takeover:
                    self.server.hub.publish(
                        state["id"],
                        "control_transferred",
                        {"active_session_id": sess_id, "device_label": device_label},
                    )
                else:
                    self._broadcast_match_update(state)
                resp = self._enrich_for_client(
                    state,
                    {"id": sess_id, "match_id": state["id"], "device_label": device_label},
                )
                return self._send_json(200, resp, extra_headers=[("Set-Cookie", cookie)])

            if path == "/api/handoff/claim":
                token = (body.get("token") or "").strip()
                if not token:
                    return self._send_json(400, {"error": "Handoff token is required."})
                state, sess_tok, sess_id, mode, revoked_others = self.server.store.claim_handoff(token, device_label)
                cookie = self._build_set_cookie(state["id"], sess_tok)
                if revoked_others:
                    self.server.hub.publish(
                        state["id"],
                        "control_transferred",
                        {"active_session_id": sess_id, "device_label": device_label},
                    )
                else:
                    self._broadcast_match_update(state)
                resp = self._enrich_for_client(
                    state,
                    {"id": sess_id, "match_id": state["id"], "device_label": device_label},
                )
                resp["mode"] = mode
                resp["revoked_others"] = revoked_others
                return self._send_json(200, resp, extra_headers=[("Set-Cookie", cookie)])

            m_ev = re.match(r"^/api/matches/([^/]+)/events$", path)
            if m_ev:
                match_id = m_ev.group(1)
                sess = self._require_umpire(match_id)
                if not sess:
                    return
                event_type = body.get("event_type") or ""
                payload = body.get("payload") or {}
                expected_version = body.get("expected_version")
                if expected_version is not None:
                    expected_version = int(expected_version)
                state = self.server.store.append_event(
                    match_id, event_type, payload, sess["id"], expected_version=expected_version
                )
                self._broadcast_match_update(state)
                return self._send_json(200, self._enrich_for_client(state, sess))

            m_undo = re.match(r"^/api/matches/([^/]+)/undo$", path)
            if m_undo:
                match_id = m_undo.group(1)
                sess = self._require_umpire(match_id)
                if not sess:
                    return
                expected_version = body.get("expected_version")
                if expected_version is not None:
                    expected_version = int(expected_version)
                state = self.server.store.undo_last_event(match_id, expected_version=expected_version)
                self._broadcast_match_update(state)
                return self._send_json(200, self._enrich_for_client(state, sess))

            m_ho = re.match(r"^/api/matches/([^/]+)/handoff$", path)
            if m_ho:
                match_id = m_ho.group(1)
                sess = self._require_umpire(match_id)
                if not sess:
                    return
                mode = body.get("mode") or "takeover"
                expires_raw = body.get("expires_minutes")
                expires_minutes = int(expires_raw) if expires_raw not in (None, "", 0, "0") else None
                label = body.get("label") or ""
                link = self.server.store.create_handoff_link(
                    match_id, sess["id"], mode=mode, expires_minutes=expires_minutes, label=label
                )
                origin = (body.get("base_origin") or "").strip().rstrip("/")
                if not origin or not (origin.startswith("http://") or origin.startswith("https://")):
                    origin = self._public_origin()
                url = f"{origin}/handoff/{link['token']}"
                svg = qr_svg(url, quiet=3, module_px=6)
                return self._send_json(
                    201,
                    {
                        "id": link["id"],
                        "mode": link["mode"],
                        "label": link["label"],
                        "expires_at": link["expires_at"],
                        "url": url,
                        "qr_svg": svg,
                        "created_at": link["created_at"],
                    },
                )

            m_pin = re.match(r"^/api/matches/([^/]+)/pin$", path)
            if m_pin:
                match_id = m_pin.group(1)
                sess = self._require_umpire(match_id)
                if not sess:
                    return
                new_pin = str(body.get("pin") or "").strip()
                self.server.store.update_pin(match_id, new_pin)
                return self._send_json(200, {"ok": True})

            m_logout = re.match(r"^/api/matches/([^/]+)/logout$", path)
            if m_logout:
                match_id = m_logout.group(1)
                tok = self._extract_token(match_id)
                sess = self.server.store.get_active_session(match_id, tok)
                if sess:
                    self.server.store.revoke_session(match_id, sess["id"], reason="logged_out")
                    state = self.server.store.get_match_state(match_id)
                    if state:
                        self._broadcast_match_update(state)
                clear = self._build_set_cookie(match_id, "", clear=True)
                return self._send_json(200, {"ok": True}, extra_headers=[("Set-Cookie", clear)])

            return self._send_json(404, {"error": "Endpoint not found."})
        except PermissionError as exc:
            return self._send_json(401, {"error": str(exc)})
        except LookupError as exc:
            return self._send_json(404, {"error": str(exc)})
        except RuntimeError as exc:
            if str(exc).startswith("CONFLICT:"):
                match_id = path.split("/")[3] if len(path.split("/")) > 3 else ""
                latest = self.server.store.get_match_state(match_id) if match_id else None
                return self._send_json(
                    409,
                    {
                        "error": "Another update was just recorded. Synced to latest ball.",
                        "code": "VERSION_CONFLICT",
                        "match": latest,
                    },
                )
            return self._send_json(500, {"error": str(exc)})
        except ValueError as exc:
            return self._send_json(400, {"error": str(exc)})
        except Exception as exc:
            return self._send_json(500, {"error": str(exc)})

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            m_del = re.match(r"^/api/matches/([^/]+)$", path)
            if m_del:
                match_id = m_del.group(1)
                user = self._require_user()
                if not user:
                    return
                owner = self.server.store.get_match_owner(match_id)
                if owner is None:
                    return self._send_json(404, {"error": "Match not found."})
                if owner != user["id"]:
                    return self._send_json(403, {"error": "Only the account that created this match can delete it."})
                self.server.store.delete_match(match_id)
                return self._send_json(200, {"ok": True})

            m_sess = re.match(r"^/api/matches/([^/]+)/sessions/([^/]+)$", path)
            if m_sess:
                match_id, target_sid = m_sess.group(1), m_sess.group(2)
                sess = self._require_umpire(match_id)
                if not sess:
                    return
                ok = self.server.store.revoke_session(match_id, target_sid, reason="revoked")
                self.server.hub.publish(match_id, "session_revoked", {"session_id": target_sid})
                return self._send_json(200, {"ok": ok})

            m_ho = re.match(r"^/api/matches/([^/]+)/handoff/([^/]+)$", path)
            if m_ho:
                match_id, link_id = m_ho.group(1), m_ho.group(2)
                sess = self._require_umpire(match_id)
                if not sess:
                    return
                ok = self.server.store.revoke_handoff_link(match_id, link_id)
                return self._send_json(200, {"ok": ok})

            m_del = re.match(r"^/api/matches/([^/]+)$", path)
            if m_del:
                match_id = m_del.group(1)
                sess = self._require_umpire(match_id)
                if not sess:
                    return
                self.server.store.delete_match(match_id)
                return self._send_json(200, {"ok": True})

            return self._send_json(404, {"error": "Endpoint not found."})
        except Exception as exc:
            return self._send_json(500, {"error": str(exc)})

    def _handle_sse(self, match_id: str) -> None:
        state = self.server.store.get_match_state(match_id)
        if not state:
            return self._send_json(404, {"error": "Match not found."})

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self._add_security_headers()
        self.end_headers()

        q = self.server.hub.subscribe(match_id)
        try:
            init_payload = {
                "version": state["version"],
                "state": state,
                "active_device_count": self.server.store.count_active_sessions(match_id),
            }
            self.wfile.write(f"event: update\ndata: {json.dumps(init_payload)}\n\n".encode("utf-8"))
            self.wfile.flush()

            while True:
                try:
                    msg = q.get(timeout=18.0)
                    chunk = f"event: {msg['event']}\ndata: {json.dumps(msg['data'])}\n\n".encode("utf-8")
                except queue.Empty:
                    chunk = b": keepalive\n\n"
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.server.hub.unsubscribe(match_id, q)


def create_app_server(host: str = "127.0.0.1", port: int = 8080, db_path: str | Path = DEFAULT_DB_PATH) -> StrykServer:
    store = StrykStore(db_path)
    hub = EventHub()
    return StrykServer((host, port), StrykHandler, store, hub)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Stryk! cricket scoring server.")
    parser.add_argument("--host", default=os.environ.get("STRYK_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", os.environ.get("STRYK_PORT", "8080"))))
    parser.add_argument("--db", default=os.environ.get("STRYK_DB", str(DEFAULT_DB_PATH)))
    args = parser.parse_args()

    server = create_app_server(host=args.host, port=args.port, db_path=args.db)
    lan_ip = server.lan_ip
    print(f"Stryk! cricket scoring server running on:")
    print(f"  Local:   http://127.0.0.1:{args.port}")
    if lan_ip and args.host in ("0.0.0.0", "::"):
        print(f"  Network: http://{lan_ip}:{args.port}  (open this on phones on the same Wi-Fi)")
    print(f"  DB:      {args.db}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Stryk!...")
        server.shutdown()


if __name__ == "__main__":
    main()
