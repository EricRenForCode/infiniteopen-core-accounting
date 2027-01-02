"""An upgraded installation can keep its existing environment file."""

import tomllib
from pathlib import Path

from app.config import Settings


def test_release_version_with_legacy_env(tmp_path, monkeypatch):
    project = Path(__file__).resolve().parents[2] / "pyproject.toml"
    release = tomllib.loads(project.read_text())["project"]["version"]
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("APP_VERSION", raising=False)
    assert Settings().APP_VERSION == release

    (tmp_path / ".env").write_text("APP_VERSION=0.1.0\n")
    assert Settings().APP_VERSION == release

    monkeypatch.setenv("APP_VERSION", "custom-build")
    assert Settings().APP_VERSION == "custom-build"
