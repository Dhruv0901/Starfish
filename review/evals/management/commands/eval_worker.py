import time
from datetime import datetime, timezone

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, close_old_connections, connection

from evals import worker


class Command(BaseCommand):
    help = "Processes captured searches, draws samples, recovers claims and removes expired data. Stop it with Ctrl+C at any time."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="one full pass, then exit")
        parser.add_argument("--clock", help="local only: close sampling days as if it were this time, such as 2026-12-31T01:00")

    def handle(self, *args, once, clock, **options):
        if clock:
            if not settings.LOCAL or not once:
                raise CommandError("--clock is a local test aid. Use it with --once in a local environment")
            clock = datetime.fromisoformat(clock)
            clock = clock.astimezone(timezone.utc) if clock.tzinfo else clock.replace(tzinfo=timezone.utc)
        if once:
            total = worker.fast_pass() + worker.slow_pass(clock)
            worker.beat(dict(total))
            return self.stdout.write(f"done {dict(total)}")
        self.stdout.write("worker running")
        next_slow, wait = 0.0, 1.0
        try:
            while True:
                try:
                    total = worker.fast_pass()
                    if time.monotonic() >= next_slow:
                        total += worker.slow_pass()
                        next_slow = time.monotonic() + 60
                    worker.beat(dict(total))
                    wait = 1.0
                    if total:
                        self.stdout.write(f"done {dict(total)}")
                except DatabaseError as exc:  # each step is a transaction, so the next pass simply starts again
                    self.stderr.write(f"database problem ({type(exc).__name__}); retrying in {wait:.0f} s")
                    connection.close()
                    time.sleep(wait)
                    wait = min(60.0, wait * 2)
                close_old_connections()
                time.sleep(1)
        except KeyboardInterrupt:
            self.stdout.write("worker stopped")
