"""Persistent conversations and a single-worker queue. All writes are atomic."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Session(Input):
    title: str = Field(min_length=1, max_length=160)
    agent: str = Field(min_length=1, max_length=160)


class Schedule(Session):
    prompt: str = Field(min_length=1, max_length=64000)
    start: datetime
    zone: str
    frequency: Literal["once", "daily", "weekdays", "weekly"]
    session_id: str | None = None

    @field_validator("zone")
    @classmethod
    def check_zone(cls, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Choose a valid IANA time zone.") from exc
        return value

    @model_validator(mode="after")
    def check_local_time(self):
        if self.start.tzinfo or self.start.year < 2000 or self.start.year > 2099:
            raise ValueError("Enter a local date and time between 2000 and 2099.")
        return self

    def next_run(self, after: datetime) -> str | None:
        zone = ZoneInfo(self.zone)
        day = max(self.start.date(), after.astimezone(zone).date())
        if self.frequency == "once":
            day = self.start.date()
        while True:
            local = datetime.combine(day, self.start.time(), zone)
            instant = local.astimezone(UTC)
            allowed = (
                self.frequency in ("once", "daily")
                or (self.frequency == "weekdays" and day.weekday() < 5)
                or (
                    self.frequency == "weekly" and day.weekday() == self.start.weekday()
                )
            )
            # Skip nonexistent spring-forward times. Choose the first occurrence at a fold.
            if allowed and instant > after and instant.astimezone(zone) == local:
                return instant.isoformat()
            if self.frequency == "once":
                return None
            day += timedelta(days=1)


def utcnow() -> str:
    return datetime.now(UTC).isoformat()


class Store:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA foreign_keys=ON;
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS sessions(
                id TEXT PRIMARY KEY, title TEXT NOT NULL, agent TEXT NOT NULL,
                created TEXT NOT NULL, history TEXT NOT NULL DEFAULT '[]');
            CREATE TABLE IF NOT EXISTS turns(
                id INTEGER PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions,
                request_key TEXT NOT NULL, prompt TEXT NOT NULL, created TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued', output TEXT NOT NULL DEFAULT '',
                meta TEXT NOT NULL DEFAULT '{}', UNIQUE(session_id, request_key));
            CREATE INDEX IF NOT EXISTS turns_by_status ON turns(status,id);
            CREATE TABLE IF NOT EXISTS schedules(
                id TEXT PRIMARY KEY, spec TEXT NOT NULL, next_run TEXT, enabled INTEGER NOT NULL);
        """)

    def sessions(self):
        return [
            dict(r)
            for r in self.db.execute(
                "SELECT id,title,agent,created FROM sessions ORDER BY created DESC"
            )
        ]

    def new_session(self, title, agent):
        ident = uuid4().hex
        self.db.execute(
            "INSERT INTO sessions(id,title,agent,created) VALUES (?,?,?,?)",
            (ident, title, agent, utcnow()),
        )
        return ident

    def detail(self, ident):
        row = self.db.execute(
            "SELECT id,title,agent,created FROM sessions WHERE id=?", (ident,)
        ).fetchone()
        if row is None:
            raise KeyError
        turns = self.db.execute(
            "SELECT id,prompt,created,status,output,meta FROM turns WHERE session_id=? ORDER BY id",
            (ident,),
        )
        return {**row, "turns": [{**r, "meta": json.loads(r["meta"])} for r in turns]}

    def enqueue(self, sid, key, prompt):
        self.db.execute(
            "INSERT INTO turns(session_id,request_key,prompt,created) VALUES (?,?,?,?) ON CONFLICT(session_id,request_key) DO NOTHING",
            (sid, key, prompt, utcnow()),
        )

    def claim(self):
        with self.db:
            job = self.db.execute("""
                SELECT t.id,t.session_id,t.prompt,s.agent,s.history FROM turns t
                JOIN sessions s ON s.id=t.session_id WHERE t.status='queued' ORDER BY t.id LIMIT 1
            """).fetchone()
            if job:
                self.db.execute(
                    "UPDATE turns SET status='running' WHERE id=?", (job["id"],)
                )
            return job

    def finish(self, job, result):
        reply = result["reply"]
        ok = reply["status"] == "completed"
        meta = {
            k: result[k]
            for k in ("tools", "files", "tokens", "capacity")
            if k in result
        }
        if ok:
            meta.update(model=reply["model"], requests=reply["model_requests"])
        with self.db:
            self.db.execute(
                "UPDATE turns SET status=?,output=?,meta=? WHERE id=?",
                (
                    reply["status"],
                    reply["output"] if ok else reply["message"],
                    json.dumps(meta),
                    job["id"],
                ),
            )
            if ok:
                self.db.execute(
                    "UPDATE sessions SET history=? WHERE id=?",
                    (json.dumps(result["history"]), job["session_id"]),
                )

    def schedules(self):
        return [
            {
                "id": r["id"],
                **json.loads(r["spec"]),
                "next_run": r["next_run"],
                "enabled": bool(r["enabled"]),
                "last_session": r["last_session"],
            }
            for r in self.db.execute(
                """SELECT s.*, (SELECT session_id FROM turns WHERE request_key GLOB s.id || '/*' ORDER BY id DESC LIMIT 1) AS last_session
                   FROM schedules s ORDER BY next_run IS NULL,next_run,id"""
            )
        ]

    def tick(self, now):
        # Materialize each occurrence and advance its schedule in the same transaction.
        with self.db:
            due = self.db.execute(
                "SELECT * FROM schedules WHERE enabled=1 AND next_run<=? ORDER BY next_run",
                (now.isoformat(),),
            ).fetchall()
            for row in due:
                spec = Schedule.model_validate_json(row["spec"])
                sid = spec.session_id or self.new_session(spec.title, spec.agent)
                self.enqueue(sid, row["id"] + "/" + row["next_run"], spec.prompt)
                following = spec.next_run(now)
                self.db.execute(
                    "UPDATE schedules SET next_run=?, enabled=? WHERE id=?",
                    (following, bool(following), row["id"]),
                )
