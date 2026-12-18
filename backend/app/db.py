"""SQLite storage for ordinary business data. Evidence never goes here (see evidence.py)."""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS centers (id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, role TEXT NOT NULL CHECK(role IN ('caregiver','center')),
  center_id TEXT NOT NULL REFERENCES centers(id), display_name TEXT NOT NULL, pw_hash TEXT NOT NULL,
  failed_count INTEGER NOT NULL DEFAULT 0, locked_until TEXT);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), csrf TEXT NOT NULL,
  created_at TEXT NOT NULL, last_seen TEXT NOT NULL, expires_at TEXT NOT NULL, kind TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS clients (
  id TEXT PRIMARY KEY, client_no TEXT UNIQUE NOT NULL, center_id TEXT NOT NULL REFERENCES centers(id),
  name TEXT NOT NULL, age INTEGER, grade TEXT, sido TEXT, sigungu TEXT, income_class TEXT, lives_alone TEXT,
  mobility TEXT, cert_expiry TEXT, contract_first_visit TEXT, first_visit_logged TEXT, family_names TEXT DEFAULT '[]');
CREATE TABLE IF NOT EXISTS assignments (caregiver_id TEXT NOT NULL, client_id TEXT NOT NULL, PRIMARY KEY(caregiver_id, client_id));
CREATE TABLE IF NOT EXISTS tags (uid TEXT PRIMARY KEY, client_id TEXT NOT NULL REFERENCES clients(id), label TEXT, kind TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS visits (
  id TEXT PRIMARY KEY, client_id TEXT NOT NULL REFERENCES clients(id), caregiver_id TEXT NOT NULL REFERENCES users(id),
  date TEXT NOT NULL, sched_start TEXT NOT NULL, sched_end TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'scheduled',
  start_method TEXT, started_at TEXT, ended_at TEXT, end_method TEXT, start_tag TEXT, rq_snapshot TEXT NOT NULL DEFAULT '[]',
  seeded_history INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS memos (
  id INTEGER PRIMARY KEY AUTOINCREMENT, visit_id TEXT NOT NULL REFERENCES visits(id), version INTEGER NOT NULL,
  text TEXT NOT NULL, followup_answers_json TEXT NOT NULL DEFAULT '[]', content_hash TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE(visit_id, version));
CREATE TABLE IF NOT EXISTS analyses (
  visit_id TEXT PRIMARY KEY, memo_version INTEGER NOT NULL, override_version INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL, source TEXT, message TEXT, result_json TEXT NOT NULL DEFAULT '{}', overrides_json TEXT NOT NULL DEFAULT '{}',
  updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS topic_state (
  client_id TEXT NOT NULL, topic TEXT NOT NULL, status TEXT NOT NULL, evidence TEXT, visit_id TEXT, since TEXT, updated_at TEXT NOT NULL,
  PRIMARY KEY(client_id, topic));
CREATE TABLE IF NOT EXISTS rec_jobs (
  id TEXT PRIMARY KEY, visit_id TEXT NOT NULL, client_id TEXT NOT NULL, input_key TEXT NOT NULL, status TEXT NOT NULL,
  result_json TEXT, diagnostics_json TEXT, created_at TEXT NOT NULL, created_mono REAL NOT NULL, finished_at TEXT, superseded INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS rec_jobs_key ON rec_jobs(input_key);
CREATE TABLE IF NOT EXISTS required_questions (
  id TEXT PRIMARY KEY, client_id TEXT NOT NULL, qtype TEXT NOT NULL, status TEXT NOT NULL, rq_version INTEGER NOT NULL DEFAULT 1,
  set_by_reply_id TEXT, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rq_answers (
  visit_id TEXT NOT NULL, rq_id TEXT NOT NULL, rq_version INTEGER NOT NULL, answer TEXT NOT NULL, share_consent INTEGER NOT NULL,
  stale INTEGER NOT NULL DEFAULT 0, answered_at TEXT NOT NULL, PRIMARY KEY(visit_id, rq_id));
CREATE TABLE IF NOT EXISTS handover (
  id TEXT PRIMARY KEY, client_id TEXT NOT NULL, kind TEXT NOT NULL, payload_json TEXT NOT NULL, source_visit_id TEXT,
  delivered_visit_id TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS replies (
  id TEXT PRIMARY KEY, client_id TEXT NOT NULL, version INTEGER NOT NULL, text TEXT NOT NULL, status TEXT NOT NULL,
  case_id TEXT, updated_by TEXT, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cases (
  id TEXT PRIMARY KEY, center_id TEXT NOT NULL, client_id TEXT NOT NULL, visit_id TEXT, caregiver_id TEXT, ctype TEXT NOT NULL,
  status TEXT NOT NULL, idempotency_key TEXT UNIQUE, content_hash TEXT, payload_json TEXT NOT NULL DEFAULT '{}',
  evidence_state TEXT NOT NULL DEFAULT 'none', evidence_first_received_at TEXT, review_confirmed_at TEXT,
  direct_reconfirm_note TEXT, external_note TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS case_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT NOT NULL, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, note TEXT);
CREATE TABLE IF NOT EXISTS ledger (
  id TEXT PRIMARY KEY, client_id TEXT NOT NULL, program_code TEXT, program_name TEXT NOT NULL, source TEXT, category TEXT,
  status TEXT NOT NULL, days_json TEXT NOT NULL DEFAULT '[]', start_date TEXT, end_date TEXT, note TEXT, renew_status TEXT,
  origin TEXT NOT NULL DEFAULT 'manual', updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS checklist_state (
  client_id TEXT NOT NULL, item_no INTEGER NOT NULL, evidence_key TEXT NOT NULL, state TEXT NOT NULL, updated_at TEXT NOT NULL,
  PRIMARY KEY(client_id, item_no, evidence_key));
CREATE TABLE IF NOT EXISTS deferrals (
  client_id TEXT NOT NULL, target_key TEXT NOT NULL, action TEXT NOT NULL, until TEXT, visit_id TEXT, updated_at TEXT NOT NULL,
  PRIMARY KEY(client_id, target_key));
CREATE TABLE IF NOT EXISTS field_status (
  visit_id TEXT NOT NULL, target_key TEXT NOT NULL, answer TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(visit_id, target_key));
CREATE TABLE IF NOT EXISTS care_records (
  visit_id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE NOT NULL, content_hash TEXT NOT NULL, minutes_json TEXT NOT NULL,
  statuses_json TEXT NOT NULL, special_note TEXT, caregiver_sig_sha256 TEXT NOT NULL, recipient_sig_sha256 TEXT,
  recipient_sign_skipped INTEGER NOT NULL, demo_auto_allocated INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS public_cache (
  cache_key TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, kst_date TEXT NOT NULL, status TEXT NOT NULL, payload_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS secrets (name TEXT PRIMARY KEY, blob TEXT NOT NULL, hint TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT);
CREATE TABLE IF NOT EXISTS app_settings (k TEXT PRIMARY KEY, v TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT);
CREATE TABLE IF NOT EXISTS api_calls (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, kst_date TEXT NOT NULL, provider TEXT NOT NULL, purpose TEXT NOT NULL,
  model TEXT, ok INTEGER NOT NULL, code TEXT, http_status INTEGER, input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0, cost_usd REAL, cost_kind TEXT, billed INTEGER NOT NULL DEFAULT 0, message TEXT);
CREATE INDEX IF NOT EXISTS api_calls_date ON api_calls(kst_date, provider);
CREATE TABLE IF NOT EXISTS doc_checks (
  client_id TEXT NOT NULL, target_key TEXT NOT NULL, doc_id TEXT NOT NULL, state TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT,
  PRIMARY KEY(client_id, target_key, doc_id));
CREATE TABLE IF NOT EXISTS guardian_notice (
  client_id TEXT NOT NULL, target_key TEXT NOT NULL, share_allowed INTEGER NOT NULL DEFAULT 0, relation TEXT, scope TEXT NOT NULL DEFAULT 'basic',
  consent_at TEXT, consent_visit_id TEXT, delivered_at TEXT, remind_on TEXT, updated_at TEXT NOT NULL, updated_by TEXT,
  PRIMARY KEY(client_id, target_key));
"""

MIGRATIONS = [
    # (table, column, DDL) — additive only, never drops or rewrites existing rows
    ("users", "is_admin", "ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0"),
]


class DB:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            for table, col, ddl in MIGRATIONS:
                cols = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})").fetchall()}
                if col not in cols:
                    self.conn.execute(ddl)

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self.lock:
            return self.conn.execute(sql, tuple(params))

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        with self.lock:
            r = self.conn.execute(sql, tuple(params)).fetchone()
        return dict(r) if r else None

    def all(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, tuple(params)).fetchall()]

    def tx(self):
        return _Tx(self)

    def close(self) -> None:
        with self.lock:
            self.conn.close()


class _Tx:
    def __init__(self, db: DB):
        self.db = db

    def __enter__(self):
        self.db.lock.acquire()
        self.db.conn.execute("BEGIN IMMEDIATE")
        return self.db

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type:
                self.db.conn.execute("ROLLBACK")
            else:
                self.db.conn.execute("COMMIT")
        finally:
            self.db.lock.release()
        return False


def dumps(o: Any) -> str:
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def loads(s: str | None, default: Any = None) -> Any:
    if s is None or s == "":
        return default
    return json.loads(s)
