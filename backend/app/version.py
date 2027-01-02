"""Release version shared by the application and the Python build."""

import re
from importlib.metadata import Distribution, version
from pathlib import Path


def _release_version(project: Path) -> str:
    # Source archives and installed wheels carry metadata from the original build.
    if (project / "PKG-INFO").is_file():
        return Distribution.at(project).version
    if not (project / "pyproject.toml").is_file():
        return version("core-accounting")

    path = project.parent / "VERSION"
    value = re.sub(r"\r?\n\Z", "", path.read_bytes().decode("utf-8"))
    parts = value.split(".")
    if len(parts) != 3 or not all(re.fullmatch(r"0|[1-9][0-9]*", part) for part in parts):
        raise ValueError(f"{path} must contain major.minor.patch without leading zeros")
    return value


__version__ = _release_version(Path(__file__).resolve().parents[1])
