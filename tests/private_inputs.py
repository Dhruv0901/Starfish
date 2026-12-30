"""Availability of the optional, local evaluation bundle."""
import pytest

from shopping_assistant import INPUTS

FILES = (
    "catalogue.toml", "au-listings.toml", "search-cache-policy.toml",
    "retrieval-benchmark.toml", "au-benchmark.toml", "au-regressions.jsonl",
    "routing-cases.jsonl", "e2e-cases.toml",
)
MISSING = [name for name in FILES if not (INPUTS / name).is_file()]
if INPUTS.exists() and MISSING:
    raise pytest.UsageError(f"Incomplete private test bundle in {INPUTS}. Missing {', '.join(MISSING)}")

AVAILABLE = not MISSING
REASON = "requires the private input bundle (see README)"
needs_inputs = pytest.mark.skipif(not AVAILABLE, reason=REASON)


def require_inputs():
    """Check before constructing a module's shared search index."""
    if not AVAILABLE:
        pytest.skip(REASON, allow_module_level=True)
