"""Find the Python projects that CI can lint and test.

A project qualifies when its pyproject.toml lists both ruff and pytest in the
`dev` dependency group. Prints `projects=<JSON list of directories>`, the format
GitHub Actions expects in $GITHUB_OUTPUT. Notices go to stderr.
"""

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

REQUIRED_TOOLS = {"ruff", "pytest"}


def tracked_pyprojects() -> list[Path]:
    output = subprocess.run(
        ["git", "ls-files", "-z", "--", "pyproject.toml", "*/pyproject.toml"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    paths = [Path(name) for name in output.split("\0") if name]
    # Hidden folders such as .agents hold vendored code, not the student's work.
    return [p for p in paths if not any(part.startswith(".") for part in p.parts)]


def dev_dependencies(pyproject: Path) -> set[str]:
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    requirements = data.get("dependency-groups", {}).get("dev", [])
    names = set()
    for requirement in requirements:
        # Skip non-string entries such as {include-group = "..."}.
        if isinstance(requirement, str):
            match = re.match(r"\s*([A-Za-z0-9._-]+)", requirement)
            if match:
                names.add(match.group(1).lower())
    return names


def main() -> None:
    projects = []
    for pyproject in tracked_pyprojects():
        missing = REQUIRED_TOOLS - dev_dependencies(pyproject)
        if missing:
            print(
                f"::notice file={pyproject}::Skipped: the dev dependency group "
                f"is missing {', '.join(sorted(missing))}",
                file=sys.stderr,
            )
        else:
            projects.append(pyproject.parent.as_posix())
    if not projects:
        print(
            "::notice::No project has both ruff and pytest; nothing to check",
            file=sys.stderr,
        )
    print(f"projects={json.dumps(sorted(projects))}")


if __name__ == "__main__":
    main()
