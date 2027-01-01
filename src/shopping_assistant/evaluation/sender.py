"""The one thread and the one connection that write captured events. Loaded only when collection is on.

Its database user can add rows to two inbox tables and read the kill switch, nothing else. Rows are unique by
environment and request ID, so sending a batch again after a lost acknowledgement changes nothing."""

import json
import random
import sys
import threading
import time
import uuid
from datetime import datetime, timezone

import psycopg

from .capture import MAX_EVENT_BYTES, without_content

CONNECT_SECONDS = 3
STATEMENT_MS = 3000
ATTEMPTS = 6  # about a minute of waiting, then the batch is given up and counted
MAX_BACKOFF_SECONDS = 20
MAX_AGE_SECONDS = 600
REPORT_SECONDS = 10

_POLICY = "SELECT content_enabled FROM evals_policy WHERE id = 1"
# The kill switch is read again inside the write itself, so nothing that was already on its way gets past it.
_INSERT = """
INSERT INTO evals_inbox (environment, request_id, event, payload, received_at)
SELECT %(environment)s, %(request_id)s, CASE WHEN ok THEN %(event)s ELSE %(bare)s END::jsonb,
       CASE WHEN ok THEN %(payload)s END::jsonb, now()
FROM (SELECT COALESCE((SELECT content_enabled FROM evals_policy WHERE id = 1), false) OR %(payload)s::text IS NULL AS ok) p
ON CONFLICT DO NOTHING"""
_REPORT = """INSERT INTO evals_senderreport (environment, instance, seq, counts, at) VALUES (%s, %s, %s, %s::jsonb, now())
ON CONFLICT DO NOTHING"""


class Sender:
    def __init__(self, capture, connect=None):
        self.capture, self.settings = capture, capture.settings
        self.connect = connect or self._connect
        self.conn = None
        self.stop = threading.Event()
        self.deadline = None  # set once, on shutdown
        self.instance, self.seq, self.reported = uuid.uuid4().hex, 0, {}
        self.pending_report = None
        self.next_policy = self.next_report = self.next_line = 0.0
        self.last_success = None
        capture.wake.set()  # read the kill switch at once, so that sharing works from the first second
        self.thread = threading.Thread(target=self._run, name="evaluation-sender", daemon=True)
        self.thread.start()

    def _connect(self):
        return psycopg.connect(self.settings.url, connect_timeout=CONNECT_SECONDS, application_name="starfish-eval-ingest",
                               options=f"-c statement_timeout={STATEMENT_MS} -c lock_timeout={STATEMENT_MS}",
                               keepalives_idle=5, keepalives_interval=2, keepalives_count=2, tcp_user_timeout=5000)

    # --- the loop ----------------------------------------------------------------------------------------------------

    def _run(self):
        while True:
            self.capture.wake.wait(0 if self.stop.is_set() else 1.0)
            self.capture.wake.clear()
            try:
                self._policy()
                while batch := self.capture.take():
                    self._deliver(batch)
                    if self.deadline and time.monotonic() >= self.deadline:
                        break
                self._report()
            except Exception as exc:  # the thread must outlive any surprise. The type only, never the message
                self.capture._count(f"sender_{type(exc).__name__}"[:40])
                self._drop_connection()
                self.stop.wait(1)
            self._line()
            if self.stop.is_set():
                self._drop_connection()
                return

    def _database(self):
        if self.conn is None or self.conn.closed:
            self.conn = self.connect()
        return self.conn

    def _drop_connection(self):
        conn, self.conn = self.conn, None
        try:
            if conn:
                conn.close()
        except Exception:
            pass

    def _policy(self):
        """Reads the kill switch. When it cannot be read, permission simply runs out: see Capture.allow_content."""
        if time.monotonic() < self.next_policy or self.settings.mode != "review":
            return
        self.next_policy = time.monotonic() + self.settings.policy_seconds
        try:
            with self._database().transaction():
                row = self.conn.execute(_POLICY).fetchone()
        except (psycopg.Error, OSError):
            self.capture._count("policy_unread")
            return self._drop_connection()
        self.capture.allow_content(bool(row and row[0]))

    def _row(self, item):
        queued_at, event, payload = item
        fields = json.loads(event)
        return {"environment": fields["environment"], "request_id": fields["request_id"], "event": event,
                "bare": without_content(event) if payload else event, "payload": payload}

    def _deliver(self, batch):
        oldest = time.monotonic() - MAX_AGE_SECONDS
        fresh = [i for i in batch if i[0] >= oldest and len(i[1]) <= MAX_EVENT_BYTES]
        self.capture._count("dropped_stale", len(batch) - len(fresh))
        rows = [self._row(i) for i in fresh]
        for attempt in range(ATTEMPTS):
            if not rows:
                return
            try:
                with self._database().transaction():
                    self.conn.cursor().executemany(_INSERT, rows)
                return self._sent(len(rows))
            except (psycopg.DataError, psycopg.IntegrityError):
                return self._one_by_one(rows)
            except (psycopg.Error, OSError):
                self._drop_connection()
                self.capture._count("retries")
            wait = min(MAX_BACKOFF_SECONDS, 0.5 * 2 ** attempt) * random.uniform(0.5, 1.5)
            if self.deadline:
                wait = min(wait, self.deadline - time.monotonic())
                if wait <= 0:
                    break
                time.sleep(wait)
            else:
                self.stop.wait(wait)
        self.capture._count("dropped_unreachable", len(rows))

    def _one_by_one(self, rows):
        """One bad row must not take the good ones with it."""
        for row in rows:
            try:
                with self._database().transaction():
                    self.conn.execute(_INSERT, row)
                self._sent(1)
            except (psycopg.DataError, psycopg.IntegrityError):
                self.capture._count("dropped_invalid")
            except (psycopg.Error, OSError):
                self._drop_connection()
                self.capture._count("dropped_unreachable")

    def _sent(self, rows):
        self.capture._count("sent", rows)
        self.last_success = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # --- health, apart from the events --------------------------------------------------------------------------------

    def _report(self):
        """Adds what changed since the last stored report. The number makes a repeated report count once."""
        if time.monotonic() < self.next_report and not self.stop.is_set():
            return
        self.next_report = time.monotonic() + REPORT_SECONDS
        if self.pending_report is None:
            now = self.capture.health()
            changed = {k: v - self.reported.get(k, 0) for k, v in now.items()
                       if k not in ("depth", "peak_depth") and v != self.reported.get(k, 0)}
            self.seq += 1
            self.pending_report = (now, self.seq, json.dumps(changed | {k: now.get(k, 0) for k in ("depth", "peak_depth")}))
        now, seq, counts = self.pending_report
        try:
            with self._database().transaction():
                self.conn.execute(_REPORT, (self.settings.environment, self.instance, seq, counts))
            self.reported, self.pending_report = now, None
        except (psycopg.Error, OSError):
            self._drop_connection()

    def _line(self):
        """One line of numbers a minute in the service's own log, so an outage of this database is still visible."""
        if time.monotonic() < self.next_line and not self.stop.is_set():
            return
        self.next_line = time.monotonic() + 60
        print("starfish_eval_health " + json.dumps(self.capture.health() | {"last_success": self.last_success}),
              file=sys.stderr, flush=True)

    def close(self, seconds):
        self.deadline = time.monotonic() + seconds
        self.stop.set()
        self.capture.wake.set()
        self.thread.join(seconds + CONNECT_SECONDS)
