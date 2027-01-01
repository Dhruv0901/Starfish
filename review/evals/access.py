"""Who may do what. Every view is wrapped by `allow`, and a page without it does not exist: urls.py asserts so."""

import hashlib
import hmac
from functools import wraps

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from .models import Audit, Policy

ROLES = {
    "analyst": "Sees totals only.",
    "reviewer": "Scores the cases assigned to them.",
    "lead": "Opens shared searches, settles disputes and approves regression cases.",
    "operator": "Runs retention, switches and health. Sees no shopper text.",
}


def roles(user) -> set[str]:
    """Group names are the only source. A Django superuser gets nothing extra here."""
    if not hasattr(user, "_roles"):
        user._roles = set(user.groups.values_list("name", flat=True)) & ROLES.keys() if user.is_active else set()
    return user._roles


def allow(*names, content=False):
    """`content` marks a page that shows shopper text, which the operator can suspend for everyone at once."""
    def wrap(view):
        @wraps(view)
        @login_required
        def inner(request, *args, **kwargs):
            if not roles(request.user) & set(names):
                audit(request.user, "denied", request.resolver_match.view_name, "forbidden")
                raise PermissionDenied
            if content and not Policy.objects.filter(id=1, review_access_enabled=True).exists():
                raise PermissionDenied("suspended")
            return view(request, *args, **kwargs)
        inner.allowed = names
        return inner
    return wrap


def audit(user, action: str, target="", outcome="ok") -> None:
    name = user if isinstance(user, str) else user.get_username()
    Audit.objects.create(actor=name[:150], action=action, target=str(target)[:80], outcome=outcome)


def login_key(name: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), name.strip().casefold().encode(), hashlib.sha256).hexdigest()


def context(request):
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {"environment": settings.ENVIRONMENT}
    return {"environment": settings.ENVIRONMENT, "my_roles": sorted(roles(user)), "zone": settings.DISPLAY_TIME_ZONE}
