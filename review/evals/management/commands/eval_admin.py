import getpass
import secrets
import string

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import Count

from evals import worker
from evals.access import ROLES, audit
from evals.models import Event, Profile
from evals.queue import delete_request
from evals.rules import LANGUAGES

WHO = "command line"

# The website never deletes events. It removes text only on a lead's decision, and rows only where a form replaces them.
GRANTS = {
    "ingest": [("INSERT", "evals_inbox, evals_senderreport"), ("SELECT (id, content_enabled)", "evals_policy")],
    "web": [("SELECT", "ALL TABLES IN SCHEMA public"),
            ("INSERT, UPDATE", "evals_policy, evals_case, evals_membership, evals_assignment, evals_review, evals_resolution, "
             "evals_incident, evals_regression"),
            ("INSERT", "evals_skip, evals_label, evals_audit, evals_loginfailure"), ("DELETE", "evals_loginfailure, evals_payload"),
            ("UPDATE", "evals_payload, evals_inbox"), ("UPDATE (last_login, password)", "auth_user"),
            ("INSERT, UPDATE, DELETE", "django_session"), ("USAGE", "ALL SEQUENCES IN SCHEMA public")],
    "worker": [("SELECT, INSERT, UPDATE, DELETE", "ALL TABLES IN SCHEMA public"), ("USAGE", "ALL SEQUENCES IN SCHEMA public")],
}


class Command(BaseCommand):
    help = "Accounts, switches, deletion and database permissions for the review site."

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="job", required=True)
        user = sub.add_parser("user", help="create or change a person")
        user.add_argument("name")
        user.add_argument("--roles", nargs="*", choices=sorted(ROLES), default=[], help="replaces the person's roles")
        user.add_argument("--languages", nargs="*", choices=[c for c, _ in LANGUAGES], default=[])
        user.add_argument("--password-stdin", action="store_true", help="read the password from standard input")
        user.add_argument("--generate", action="store_true", help="local only: make a password and print it once")
        user.add_argument("--disable", action="store_true", help="sign out and lock this account")
        for name, text in (("content", "whether new shared text may be stored"), ("access", "whether stored text can be opened")):
            sub.add_parser(name, help=text).add_argument("to", choices=["on", "off"])
        gone = sub.add_parser("delete", help="remove one search for good, by its request ID")
        gone.add_argument("request_id")
        gone.add_argument("--environment", default=settings.ENVIRONMENT)
        sub.add_parser("purge", help="remove what has expired").add_argument("--dry-run", action="store_true")
        grants = sub.add_parser("grants", help="give existing database users only what each process needs")
        for role in GRANTS:
            grants.add_argument(f"--{role}", metavar="DATABASE_USER")
        sub.add_parser("compare", help="count recorded searches by day, to check against the API's trace file").add_argument("trace_file")

    def handle(self, *args, job, **options):
        getattr(self, job)(**options)

    @transaction.atomic
    def user(self, name, roles, languages, password_stdin, generate, disable, **_):
        if generate and not settings.LOCAL:
            raise CommandError("--generate prints a password, so it is for local use")
        person, made = get_user_model().objects.get_or_create(username=name)
        if disable:
            person.is_active = False
            person.set_unusable_password()  # also ends every session of theirs
        elif made or password_stdin or generate:
            alphabet = string.ascii_letters + string.digits
            password = ("".join(secrets.choice(alphabet) for _ in range(20)) if generate else
                        self.stdin_line() if password_stdin else getpass.getpass("Password: "))
            try:
                validate_password(password, person)
            except ValidationError as exc:
                raise CommandError(" ".join(exc.messages)) from None
            person.is_active = True
            person.set_password(password)
            if generate:
                self.stdout.write(f"password for {name}: {password}")
        person.save()
        if not disable:
            person.groups.set([Group.objects.get_or_create(name=r)[0] for r in roles])
            Profile.objects.update_or_create(user=person, defaults={"languages": languages})
        audit(WHO, "account_changed", name, "disabled" if disable else "+".join(sorted(roles)) or "no_roles")
        self.stdout.write(f"{name}: {'disabled' if disable else ', '.join(roles) or 'no roles'}")

    def stdin_line(self):
        import sys
        return sys.stdin.readline().rstrip("\r\n")

    def content(self, to, **_):
        worker.switch(WHO, "content_enabled", to == "on")
        self.stdout.write(f"new shared text: {to}")

    def access(self, to, **_):
        worker.switch(WHO, "review_access_enabled", to == "on")
        self.stdout.write(f"reviewer access: {to}")

    def delete(self, request_id, environment, **_):
        import uuid
        try:
            request_id = uuid.UUID(request_id)
        except ValueError:
            raise CommandError("that is not a request ID") from None
        self.stdout.write("deleted" if delete_request(WHO, environment, request_id) else "not found; it will be refused if it arrives")

    def purge(self, dry_run, **_):
        self.stdout.write(("would remove " if dry_run else "removed ") + str(dict(worker.expire(dry_run))))
        if not dry_run:
            from django.utils import timezone
            Session.objects.filter(expire_date__lt=timezone.now()).delete()

    def grants(self, **given):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
            for role, rules in GRANTS.items():
                if not (name := given.get(role)):
                    continue
                who = connection.ops.quote_name(name)
                cursor.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {who}")
                cursor.execute(f"GRANT USAGE ON SCHEMA public TO {who}")
                for what, where in rules:
                    cursor.execute(f"GRANT {what} ON {where} TO {who}")
                audit(WHO, "database_grants", role)
                self.stdout.write(f"{role}: {name}")

    def compare(self, trace_file, **_):
        import json
        from collections import Counter
        from pathlib import Path
        ours, theirs = Counter(), Counter()
        for line in Path(trace_file).read_text(encoding="utf-8").splitlines():
            try:
                record = json.loads(line[line.index("{"):])
            except ValueError:
                continue
            if record.get("provider_mode") == "live" and "http_write_ok" in record:
                theirs[record["timestamp_utc"][:10]] += 1
        for day, n in Event.objects.filter(environment=settings.ENVIRONMENT).order_by().values_list("occurred_at__date").annotate(Count("id")):
            ours[day.isoformat()] = n
        for day in sorted(theirs):
            self.stdout.write(f"{day} traced {theirs[day]} recorded {ours[day]} missing {theirs[day] - ours[day]}")
