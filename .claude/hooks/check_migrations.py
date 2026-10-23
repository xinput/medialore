"""Stop hook: before Claude finishes, check that model changes have their migrations.

Runs only when a models file differs from HEAD (staged, unstaged or untracked), and only
once per stop (stop_hook_active). Same command as pre-commit and CI. A missing migration
goes to stderr with exit code 2, so Claude keeps working and creates it.
"""

import json
import os
import subprocess
import sys
from pathlib import Path


def changed_models(root: Path) -> list[str]:
    """Return changed or untracked models files under src/."""
    status = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all", "--", "src"],  # noqa: S607
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    paths = [line[3:].split(" -> ")[-1] for line in status.stdout.splitlines()]
    return [p for p in paths if p.endswith("models.py") or "/models/" in p]


def main() -> int:
    """Run the migration check when models changed."""
    data = json.load(sys.stdin)
    if data.get("stop_hook_active"):
        return 0
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR", Path.cwd())).resolve()
    if not changed_models(root):
        return 0

    env = {"SECRET": "claude-hook-only-not-a-real-secret-0123456789", **os.environ}
    result = subprocess.run(
        [  # noqa: S607
            "uv",
            "run",
            "--frozen",
            "--quiet",
            "python",
            "src/manage.py",
            "makemigrations",
            "--check",
            "--dry-run",
        ],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        sys.stderr.write(
            "Model changes without a migration (makemigrations --check failed). "
            "Create the migration before finishing:\n"
            f"{result.stdout}{result.stderr}"
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
