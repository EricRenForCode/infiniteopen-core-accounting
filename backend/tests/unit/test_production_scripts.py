"""Deployment regressions; Docker commands are mocked except config rendering."""

import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[3]


def deployment_env():
    # Do not let the developer's active deployment select the test project.
    return {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("COMPOSE_", "DB_"))
        and key not in {"NGINX_PORT", "BACKEND_PORT", "POSTGRES_USER", "POSTGRES_DB"}
    }


@pytest.mark.parametrize("project_name", [None, "existing-production"])
def test_production_keeps_legacy_volume_names(tmp_path, project_name):
    if not shutil.which("docker") or subprocess.run(
        ["docker", "compose", "version"], capture_output=True
    ).returncode:
        pytest.skip("Docker Compose is needed for config rendering (no daemon required)")

    checkout = tmp_path / "company-books"
    checkout.mkdir()
    (checkout / ".env").write_text(
        "DB_PASSWORD=test_only_db_password\nDB_RO_PASSWORD=test_only_ro_password\n"
    )
    production = checkout / "docker-compose.prod.yml"
    shutil.copyfile(ROOT / "docker-compose.prod.yml", production)
    # Before the installer, production used directory/CLI/environment project
    # names and these two logical volumes. Compare resolved names, not YAML text.
    legacy = checkout / "legacy.yml"
    legacy.write_text(
        "services:\n"
        "  db:\n"
        "    image: postgres:15-alpine\n"
        "    volumes: [pgdata:/var/lib/postgresql/data]\n"
        "  redis:\n"
        "    image: redis:7-alpine\n"
        "    volumes: [redisdata:/data]\n"
        "volumes:\n"
        "  pgdata: {}\n"
        "  redisdata: {}\n"
    )
    env = deployment_env()
    if project_name:
        env["COMPOSE_PROJECT_NAME"] = project_name

    def config(path):
        return json.loads(subprocess.check_output(
            ["docker", "compose", "-f", str(path), "config", "--format", "json"],
            cwd=checkout, env=env, text=True,
        ))

    before, after = config(legacy), config(production)
    assert after["name"] == before["name"] == (project_name or checkout.name)
    for name in ("backend", "celery-worker", "nginx"):
        build = after["services"][name]["build"]
        assert Path(build["context"]).resolve() == checkout.resolve()
        assert (ROOT / build["dockerfile"]).is_file()
    for volume in ("pgdata", "redisdata"):
        assert after["volumes"][volume]["name"] == before["volumes"][volume]["name"]


@pytest.mark.parametrize("restore", [False, True])
@pytest.mark.parametrize("legacy_container", [False, True])
@pytest.mark.parametrize("override", [False, True])
def test_backup_and_restore_use_container_identifiers(
    tmp_path, restore, legacy_container, override,
):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    capture = tmp_path / "command.json"

    # Execute the actual shell command supplied to docker, with the environment
    # the database container would have received from Compose/.env. No daemon,
    # host .env sourcing, or real database is involved.
    docker = bin_dir / "docker"
    docker.write_text(f"#!{sys.executable}\n" + '''
import os, subprocess, sys
args = sys.argv[1:]
if args[0] == "compose":
    assert args[3:6] == ["exec", "-T", "db"], args
else:
    assert args[:3] == ["exec", "-i", "legacy-db"], args
env = os.environ.copy()
env["POSTGRES_USER"] = "Finance_Owner"
env["POSTGRES_DB"] = "Finance_Books"
sys.exit(subprocess.run(args[args.index("sh"):], env=env).returncode)
''')
    docker.chmod(0o755)

    for program in ("pg_dump", "psql"):
        tool = bin_dir / program
        tool.write_text(f"#!{sys.executable}\n" + '''
import json, os, pathlib, sys
program = pathlib.Path(sys.argv[0]).name
payload = {"program": program, "args": sys.argv[1:]}
if program == "psql":
    payload["sql"] = sys.stdin.read()
pathlib.Path(os.environ["CAPTURE_ARGS"]).write_text(json.dumps(payload))
if program == "pg_dump":
    print("-- test database dump")
''')
        tool.chmod(0o755)

    env = deployment_env()
    env.update(
        PATH=str(bin_dir) + os.pathsep + env["PATH"],
        CAPTURE_ARGS=str(capture), BACKUP_DIR=str(tmp_path / "dumps"),
    )
    if legacy_container:
        env["DB_CONTAINER"] = "legacy-db"
    if override:
        env.update(DB_USER="Override_Owner", DB_NAME="Override_Books")

    command = ["bash", str(ROOT / "backups" / "backup.sh")]
    if restore:
        archive = tmp_path / "restore.sql.gz"
        archive.write_bytes(gzip.compress(b"-- test restore\n"))
        command.extend(["--restore", str(archive)])
    subprocess.run(command, env=env, input="y\n", text=True, check=True, capture_output=True)
    actual = json.loads(capture.read_text())
    expected_user = "Override_Owner" if override else "Finance_Owner"
    expected_db = "Override_Books" if override else "Finance_Books"
    assert actual["args"][:4] == ["-U", expected_user, "-d", expected_db]
    assert actual["program"] == ("psql" if restore else "pg_dump")
    if restore:
        assert actual["sql"] == "-- test restore\n"
        assert actual["args"][4:] == ["-X", "-v", "ON_ERROR_STOP=1", "--single-transaction", "-f", "-"]
    else:
        assert actual["args"][4:] == ["--no-owner", "--no-acl", "--clean", "--if-exists"]
        archives = list((tmp_path / "dumps").glob("*.sql.gz"))
        assert len(archives) == 1
        assert gzip.decompress(archives[0].read_bytes()) == b"-- test database dump\n"


def test_local_project_and_ports_do_not_reuse_production(tmp_path):
    if not shutil.which("docker") or subprocess.run(
        ["docker", "compose", "version"], capture_output=True
    ).returncode:
        pytest.skip("Requires Compose config rendering only")

    (tmp_path / "backend").mkdir()
    shutil.copyfile(ROOT / "backend/.env.example", tmp_path / "backend/.env")
    shutil.copyfile(ROOT / "docker-compose.yml", tmp_path / "docker-compose.yml")
    config = json.loads(subprocess.check_output(
        ["docker", "compose", "--profile", "full", "config", "--format", "json"],
        cwd=tmp_path, env=deployment_env(), text=True,
    ))
    assert config["name"] == "core-accounting-dev"
    for name in ("backend", "celery-worker", "frontend"):
        service = config["services"][name]
        assert Path(service["build"]["context"]).resolve() == tmp_path.resolve()
        mount, = (m for m in service["volumes"] if m["target"] == "/VERSION")
        assert Path(mount["source"]).resolve() == tmp_path.resolve() / "VERSION"
        assert mount["read_only"]
    for volume in ("pgdata", "redisdata"):
        assert config["volumes"][volume]["name"] == f"core-accounting-dev_{volume}"
    for service, port in (("db", "5433"), ("redis", "6380")):
        binding, = config["services"][service]["ports"]
        assert (binding["host_ip"], binding["published"]) == ("127.0.0.1", port)


@pytest.fixture
def snapshot_project(tmp_path):
    """Use real shell, gzip, tar and SHA-256 tools. Fake only the Docker boundary."""
    (tmp_path / "backups").mkdir()
    script = tmp_path / "backups/backup.sh"
    shutil.copyfile(ROOT / "backups/backup.sh", script)
    (tmp_path / ".env").write_text("DB_NAME=snapshot_fixture\n")
    (tmp_path / "uploads").mkdir()
    docker = tmp_path / "docker"
    docker.write_text("""#!/bin/sh
set -eu
test "$1" = compose
shift 3
case "$1" in
    ps)
        echo db
        if [ "$2" = --all ]; then echo "${DEPLOYED-backend}"; else echo "${WRITER:-}"; fi ;;
    exec)
        case "$*" in
            *pg_dump*) echo 'SELECT 1234;'; exit "${DUMP_STATUS:-0}" ;;
            *-Atc*) echo "${EMPTY:-t}" ;;
            *psql*) cat > restored.sql; exit "${SQL_STATUS:-0}" ;;
            *) exit 80 ;;
        esac ;;
    run)
        while [ "$1" != backend ]; do shift; done
        shift 4
        cd uploads
        exec "$@" ;;
    *) exit 81 ;;
esac
""")
    docker.chmod(0o755)

    def run(*args, ok=True, **extra):
        env = deployment_env()
        env.pop("BACKUP_DIR", None)
        env.update(PATH=str(tmp_path) + os.pathsep + env["PATH"], **extra)
        result = subprocess.run(
            ["bash", str(script), *args], cwd=tmp_path, env=env, input="y\n",
            capture_output=True, text=True,
        )
        assert (result.returncode == 0) == ok, (result.stdout, result.stderr)
        return result

    return run


def test_full_snapshot_round_trip(tmp_path, snapshot_project):
    receipt = tmp_path / "uploads/银行回单.pdf"
    receipt.write_bytes(b"%PDF-1.4\x00\xff")
    snapshot_project("--full")
    snapshot, = (tmp_path / "private-backups").glob("core_accounting_*")
    assert (snapshot.stat().st_mode & 0o777) == 0o700
    assert (snapshot / ".env").stat().st_mode & 0o777 == 0o600
    assert (snapshot / ".env").read_bytes() == (tmp_path / ".env").read_bytes()
    snapshot_project("--verify", snapshot)
    snapshot_project("--restore", snapshot, ok=False)  # non-empty uploads
    receipt.unlink()
    snapshot_project("--restore", snapshot, EMPTY="f", ok=False)
    assert not (tmp_path / "restored.sql").exists()
    snapshot_project("--restore", snapshot, SQL_STATUS="3", ok=False)
    assert not receipt.exists()
    (tmp_path / ".env").write_text("DB_NAME=new_target\n")
    snapshot_project("--restore", snapshot)
    assert (tmp_path / "restored.sql").read_text() == "SELECT 1234;\n"
    assert receipt.read_bytes() == b"%PDF-1.4\x00\xff"
    assert (tmp_path / ".env").read_text() == "DB_NAME=new_target\n"


@pytest.mark.parametrize("member", ["database.sql.gz", "uploads.tar.gz", ".env", "SHA256SUMS"])
def test_bad_snapshot_rejected_before_writing(tmp_path, snapshot_project, member):
    snapshot_project("--full")
    snapshot, = (tmp_path / "private-backups").glob("core_accounting_*")
    (snapshot / member).write_bytes(b"tampered")
    snapshot_project("--verify", snapshot, ok=False)
    snapshot_project("--restore", snapshot, ok=False)
    assert not (tmp_path / "restored.sql").exists()


def test_writers_and_failed_dump_never_publish_snapshot(tmp_path, snapshot_project):
    for service in ("backend", "celery-worker"):
        snapshot_project("--full", WRITER=service, ok=False)
    snapshot_project("--full", DEPLOYED="", ok=False)
    snapshot_project("--full", DUMP_STATUS="1", ok=False)
    snapshot_project("--db-only", DUMP_STATUS="1", ok=False)
    assert not list((tmp_path / "private-backups").glob("core_accounting_*"))
    assert not list((tmp_path / "backups").glob("*.sql.gz"))


@pytest.mark.parametrize("value", [None, "", "admin123", "CHANGE_ME", "12345"])
def test_new_production_admin_requires_explicit_password(monkeypatch, value):
    from seed import initial_admin_password

    monkeypatch.setenv("ENVIRONMENT", "production")
    if value is None:
        monkeypatch.delenv("INITIAL_ADMIN_PASSWORD", raising=False)
    else:
        monkeypatch.setenv("INITIAL_ADMIN_PASSWORD", value)
    with pytest.raises(SystemExit, match="INITIAL_ADMIN_PASSWORD"):
        initial_admin_password()


def test_local_admin_and_explicit_production_password(monkeypatch):
    from seed import initial_admin_password

    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("INITIAL_ADMIN_PASSWORD", raising=False)
    assert initial_admin_password() == "admin123"
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("INITIAL_ADMIN_PASSWORD", "unique-test-fixture")
    assert initial_admin_password() == "unique-test-fixture"


def test_installer_loopback_ports_and_persistent_secrets(tmp_path):
    (tmp_path / "scripts").mkdir()
    script = tmp_path / "scripts/install.sh"
    shutil.copyfile(ROOT / "scripts/install.sh", script)
    (tmp_path / "docker-compose.prod.yml").touch()
    env = {
        "PATH": os.environ["PATH"],
        "NGINX_PORT": "127.0.0.1:18080",
        "BACKEND_PORT": "127.0.0.1:18000",
    }
    cmd = ["bash", str(script), "--write-env-only"]
    subprocess.run(cmd, cwd=tmp_path, env=env, check=True, capture_output=True)
    config = tmp_path / ".env"
    values = dict(line.split("=", 1) for line in config.read_text().splitlines() if "=" in line)
    assert config.stat().st_mode & 0o777 == 0o600
    assert values["NGINX_PORT"] == env["NGINX_PORT"]
    assert values["BACKEND_PORT"] == env["BACKEND_PORT"]
    assert values["PUBLIC_URL"] == "http://core-accounting.private:18080"
    assert len(values["INITIAL_ADMIN_PASSWORD"]) == 64
    before = config.read_bytes()
    subprocess.run(cmd, cwd=tmp_path, env=env, check=True, capture_output=True)
    assert config.read_bytes() == before
