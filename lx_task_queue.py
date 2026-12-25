"""Single worker, durable handoff. Only the payload and pending result contain text."""
import hashlib
import hmac
import sqlite3
import time
import uuid
from contextlib import closing

from cryptography.fernet import Fernet


class TaskQueue:
    RETRY = (5, 20, 60, 180, 600)
    MAX_AGE = 600

    def __init__(self, db, key):
        self.db = db
        self.cipher = Fernet(key)
        self.key = key
        with closing(self.connect()) as conn, conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, created INTEGER NOT NULL, fingerprint BLOB,
                stage TEXT NOT NULL, payload BLOB, due INTEGER NOT NULL, retries INTEGER NOT NULL)""")
            # Never run a job twice after a crash, even if we lack a result.
            conn.execute("UPDATE jobs SET stage='notify', payload=? WHERE stage='running'",
                         (self.seal("处理意外中断，结果未确认。"),))

    def connect(self):
        return sqlite3.connect(self.db, timeout=1)

    def seal(self, text):
        return self.cipher.encrypt(text.encode())

    def add(self, text):
        now = int(time.time())
        tag = hmac.digest(self.key, text.encode(), hashlib.sha256)
        with closing(self.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM jobs WHERE created<? AND stage IN ('sent','failed')", (now-86400,))
            if conn.execute("SELECT 1 FROM jobs WHERE fingerprint=? AND created>? AND stage!='failed'",
                            (tag, now-45)).fetchone():
                return "duplicate"
            if conn.execute("SELECT count(*) FROM jobs WHERE created>?", (now-3600,)).fetchone()[0] >= 20:
                return "busy"
            if conn.execute("SELECT count(*) FROM jobs WHERE payload IS NOT NULL").fetchone()[0] >= 6:
                return "busy"
            conn.execute("INSERT INTO jobs VALUES(?,?,?,'queued',?,?,0)",
                         (uuid.uuid4().hex[:12], now, tag, self.seal(text), now))
            return "ok"

    def latest(self):
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT stage, retries FROM jobs WHERE created>? ORDER BY rowid DESC LIMIT 1",
                               (int(time.time())-86400,)).fetchone()
        if not row:
            return "none"
        return "retry" if row[0] == "notify" and row[1] else row[0]

    def step(self, execute, publish):
        now = int(time.time())
        with closing(self.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("""SELECT id, created, stage, payload, retries FROM jobs
                WHERE stage IN ('queued','notify') AND due<=?
                ORDER BY stage='notify' DESC, due, rowid LIMIT 1""", (now,)).fetchone()
            if not row:
                return False
            ident, created, stage, payload, retries = row
            if stage == "queued":
                conn.execute("UPDATE jobs SET stage='running' WHERE id=?", (ident,))
        if stage == "queued":
            try:
                result = (execute(self.cipher.decrypt(payload).decode()) if now-created <= self.MAX_AGE
                          else "排队时间过长，任务已过期。")
            except Exception as err:
                print("task execution error", type(err).__name__, flush=True)
                result = "任务暂时无法完成，请稍后再试。"
            with closing(self.connect()) as conn, conn:
                conn.execute("UPDATE jobs SET payload=?, stage='notify' WHERE id=?", (self.seal(result), ident))
            return True
        try:
            publish(ident, self.cipher.decrypt(payload).decode())
            state = "sent"
        except Exception as err:
            print("task delivery error", type(err).__name__, getattr(err, "code", ""), flush=True)
            state = "notify" if retries < len(self.RETRY) else "failed"
        with closing(self.connect()) as conn, conn:
            if state == "notify":
                conn.execute("UPDATE jobs SET retries=retries+1, due=? WHERE id=?",
                             (int(time.time())+self.RETRY[retries], ident))
            else:
                conn.execute("UPDATE jobs SET stage=?, payload=NULL WHERE id=?", (state, ident))
        print("task delivery", state, flush=True)
        return True
