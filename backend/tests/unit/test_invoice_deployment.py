"""Exercise the documented invoice rollout without starting or contacting a stack."""

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[3]
SWITCHES = (
    "INVOICE_BATCH_ENABLED",
    "INVOICE_BATCH_WRITE_ENABLED",
    "INVOICE_BATCH_LLM_ENABLED",
)


@pytest.mark.parametrize("example", [".env.example", "backend/.env.example", "backend/.env.prod.example"])
def test_invoice_examples_opt_in_only(example):
    lines = (ROOT / example).read_text().splitlines()
    guide = (ROOT / "document/deployment-guide.md").read_text().splitlines()
    for key in SWITCHES:
        # A duplicate assignment later in an example must not turn a feature on.
        assert [line for line in lines if line.startswith(key + "=")] == [key + "=false"]
        assert key + "=false" in guide
    for key in ("ALIYUN_OCR_ACCESS_KEY_ID", "ALIYUN_OCR_ACCESS_KEY_SECRET"):
        assert [line for line in lines if line.startswith(key + "=")] == [key + "="]


def test_invoice_worker_receives_api_settings_and_readonly_files(tmp_path):
    if not shutil.which("docker") or subprocess.run(
        ["docker", "compose", "version"], capture_output=True
    ).returncode:
        pytest.skip("Compose config requires the Docker Compose CLI, no daemon needed")

    project = tmp_path / "invoice-setup"
    project.mkdir()
    compose = "docker-compose.prod.yml"
    shutil.copyfile(ROOT / compose, project / compose)
    # Test the documented first phase with synthetic values and no live .env.
    example = (ROOT / ".env.example").read_text()
    (project / ".env").write_text(example.replace(
        "INVOICE_BATCH_ENABLED=false", "INVOICE_BATCH_ENABLED=true",
    ))
    env = {key: os.environ[key] for key in ("PATH", "HOME") if key in os.environ}
    services = json.loads(subprocess.check_output(
        ["docker", "compose", "-f", compose, "config", "--format", "json"],
        cwd=project, env=env, text=True,
    ))["services"]
    api, worker = services["backend"], services["celery-worker"]
    for service in (worker, api):
        assert [service["environment"][key] for key in SWITCHES] == ["true", "false", "false"]
    for key in ("DATABASE_URL", "REDIS_URL"):
        assert api["environment"][key] == worker["environment"][key]
    assert "--beat" in worker["command"]

    def uploads(service):
        return next(v for v in service["volumes"] if v["target"] == "/app/uploads")

    assert uploads(worker)["source"] == uploads(api)["source"] == "uploads"
    assert uploads(worker)["read_only"]
    assert not uploads(api).get("read_only", False)
