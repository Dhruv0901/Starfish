"""Special step: copies of finished live searches for later human review. Off by default and never on the request path.

`make_capture(env)` returns None when the feature is off or its settings are unusable, so the server keeps no thread,
driver or connection. docs/human-evaluation.md has the settings, the data flow and what is never recorded."""

from .capture import Capture, make_capture

__all__ = ["Capture", "make_capture"]
