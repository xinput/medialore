"""PostToolUse hook (Edit|Write|MultiEdit): format and lint the file Claude just edited.

Python files under src/ (not migrations): ruff format, then ruff check --fix.
Templates under src/templates/: djlint --reformat, then djlint --lint.
Same tools and config as pre-commit and CI. Problems that remain go to stderr with
exit code 2, so Claude sees them and fixes them.
"""

import json
import os
import subprocess
import sys
from pathlib import Path


def run(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run a tool from the project environment."""
    return subprocess.run(  # noqa: S603
        ["uv", "run", "--frozen", "--quiet", *args],  # noqa: S607
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def main() -> int:
    """Format and lint the edited file."""
    data = json.load(sys.stdin)
    file = data.get("tool_input", {}).get("file_path")
    if not file:
        return 0
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR", Path.cwd())).resolve()
    try:
        rel = (root / file).resolve().relative_to(root).as_posix()
    except ValueError:
        return 0

    problems = []
    if rel.startswith("src/") and rel.endswith(".py") and "/migrations/" not in rel:
        run("ruff", "format", rel, cwd=root)
        lint = run("ruff", "check", "--fix", rel, cwd=root)
        if lint.returncode != 0:
            problems.append(f"ruff:\n{lint.stdout}{lint.stderr}")
    elif rel.startswith("src/templates/") and rel.endswith(".html"):
        # --reformat exits 1 when it changed the file, so only the lint result counts.
        run("djlint", "--reformat", rel, cwd=root)
        lint = run("djlint", "--lint", rel, cwd=root)
        if lint.returncode != 0:
            problems.append(f"djlint:\n{lint.stdout}{lint.stderr}")

    if problems:
        sys.stderr.write(f"Problems in {rel}:\n" + "\n".join(problems))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
