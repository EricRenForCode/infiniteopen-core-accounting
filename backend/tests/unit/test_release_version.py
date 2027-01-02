"""Repository version, build metadata and runtime version must agree."""

from pathlib import Path

import pytest

from app.config import Settings
from app.version import _release_version


ROOT = Path(__file__).resolve().parents[3]


def test_release_version_with_legacy_env(tmp_path, monkeypatch):
    release = (ROOT / "VERSION").read_text().strip()
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("APP_VERSION", raising=False)
    assert Settings().APP_VERSION == release

    (tmp_path / ".env").write_text("APP_VERSION=0.1.0\n")
    assert Settings().APP_VERSION == release

    monkeypatch.setenv("APP_VERSION", "custom-build")
    assert Settings().APP_VERSION == release


def test_source_requires_valid_root_version(tmp_path):
    project = tmp_path / "backend"
    project.mkdir()
    (project / "pyproject.toml").touch()
    path = tmp_path / "VERSION"
    with pytest.raises(FileNotFoundError, match="VERSION"):
        _release_version(project)
    for invalid in ("", "1.2", "v1.2.3", "1.02.3", "1.2.3\n\n", "1.2.3-beta"):
        path.write_text(invalid)
        with pytest.raises(ValueError, match="VERSION"):
            _release_version(project)
    path.write_bytes(b"10.2.30\r\n")
    assert _release_version(project) == "10.2.30"
