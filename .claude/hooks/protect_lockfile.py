"""PreToolUse hook (Edit|Write|MultiEdit): uv.lock is written by uv, never by hand.

Exit code 2 blocks the edit and shows the message to Claude.
"""

import json
import sys
from pathlib import PurePath


def main() -> int:
    """Block edits to uv.lock."""
    data = json.load(sys.stdin)
    file = data.get("tool_input", {}).get("file_path", "")
    if PurePath(file).name == "uv.lock":
        sys.stderr.write(
            "uv.lock is generated: change pyproject.toml and run `uv lock` "
            "instead of editing it.\n"
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
