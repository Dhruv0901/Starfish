"""python review/manage.py COMMAND. See docs/human-evaluation.md."""
import os
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))  # the event contract shared with the API
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "starfish_review.settings")
    from django.core.management import execute_from_command_line
    execute_from_command_line(sys.argv)
