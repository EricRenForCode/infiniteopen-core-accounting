#!/usr/bin/env bash
# See document/backup-restore.md. Never source a backup's .env as shell code.
set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE_FILE="${COMPOSE_FILE:-$ROOT/docker-compose.prod.yml}"
STAMP="$(date +%Y%m%d-%H%M%S)"

die() { echo "ERROR: $*" >&2; exit 1; }
compose() { docker compose -f "$COMPOSE_FILE" "$@"; }

db_exec() {
    if [[ -n "${DB_CONTAINER:-}" ]]; then
        docker exec -i "$DB_CONTAINER" "$@"
    else
        compose exec -T db "$@"
    fi
}

# Default to the identifiers of the running container, including custom installs.
dump_db() {
    db_exec sh -c 'exec pg_dump -U "${1:-${POSTGRES_USER:-accounting}}" \
        -d "${2:-${POSTGRES_DB:-core_accounting}}" --no-owner --no-acl --clean --if-exists' \
        sh "${DB_USER:-}" "${DB_NAME:-}" | gzip
}

sql() {
    db_exec sh -c 'user=${1:-${POSTGRES_USER:-accounting}}
        database=${2:-${POSTGRES_DB:-core_accounting}}
        shift 2
        exec psql -U "$user" -d "$database" -X -v ON_ERROR_STOP=1 "$@"' \
        sh "${DB_USER:-}" "${DB_NAME:-}" "$@"
}

restore_db() {
    gzip -dc "$1" | sql --single-transaction -f -
}

confirm() {
    local reply
    read -r -p "$1 [y/N] " reply || exit 1
    [[ "$reply" == y || "$reply" == Y ]] || die "Cancelled."
}

database_backup() {
    local dir="${BACKUP_DIR:-$ROOT/backups}" file
    mkdir -p "$dir"
    file="$dir/core_accounting_$STAMP.sql.gz"
    echo "Database only. Use --full during maintenance to include uploads and .env." >&2
    [[ ! -e "$file" ]] || die "Backup already exists: $file"
    local tmp
    tmp="$(mktemp "$dir/.dump.XXXXXXXX")"
    if ! dump_db > "$tmp" || ! gzip -t "$tmp"; then
        rm -f "$tmp"
        die "Database backup failed."
    fi
    mv "$tmp" "$file"
    echo "Database backup: $file"
    find "$dir" -maxdepth 1 -name 'core_accounting_*.sql.gz' -mtime +30 -type f -delete
}

# Use a one-off container with the production backend's uploads mount and UID.
# Do not run the API entrypoint (migrations/seed) during a snapshot or restore.
uploads() {
    compose run --rm --no-deps -T --entrypoint sh backend -ec 'cd /app/uploads; exec "$@"' sh "$@"
}

maintenance() {
    local running
    [[ -z "${DB_CONTAINER:-}" ]] || die "Full snapshots require Compose, not DB_CONTAINER."
    [[ -s "$ROOT/.env" ]] || die "Missing $ROOT/.env. Prepare the deployment configuration first."
    running="$(compose ps --status running --services)"
    grep -qx db <<<"$running" || die "Start the target Compose db first."
    if grep -Eq '^(backend|celery-worker)$' <<<"$running"; then
        die "Stop backend and celery-worker first. See document/backup-restore.md."
    fi
}

# Generate a fresh manifest with fixed filenames. Never interpret paths from a supplied manifest.
checksums() (
    cd "$1"
    if command -v sha256sum >/dev/null; then
        sha256sum database.sql.gz uploads.tar.gz .env
    else
        shasum -a 256 database.sql.gz uploads.tar.gz .env
    fi
)

verify() {
    local dir="$1"
    [[ -s "$dir/.env" && -f "$dir/SHA256SUMS" ]] || die "Incomplete snapshot: $dir"
    checksums "$dir" | cmp -s - "$dir/SHA256SUMS" || die "Snapshot checksum mismatch."
    gzip -t "$dir/database.sql.gz"
    tar -tzf "$dir/uploads.tar.gz" >/dev/null
    echo "Snapshot verified: $dir"
}

full_backup() (
    local dir="${BACKUP_DIR:-$ROOT/private-backups}" staging final
    maintenance
    # A mistyped project name must never create a blank uploads volume on backup.
    compose ps --all --services | grep -x backend >/dev/null ||
        die "No deployed backend in this project. Check the project name and uploads volume."
    mkdir -p "$dir"
    staging="$(mktemp -d "$dir/.partial.XXXXXXXX")"
    trap 'rm -f "$staging/database.sql.gz" "$staging/uploads.tar.gz" "$staging/.env" "$staging/SHA256SUMS"; rmdir "$staging"' EXIT
    final="$dir/core_accounting_${STAMP}_${staging##*.}"
    cp "$ROOT/.env" "$staging/.env"
    chmod 600 "$staging/.env"
    dump_db > "$staging/database.sql.gz"
    uploads tar -czf - . < /dev/null > "$staging/uploads.tar.gz"
    checksums "$staging" > "$staging/SHA256SUMS"
    verify "$staging"
    mv "$staging" "$final"
    trap - EXIT
    echo "Full snapshot (contains secrets): $final"
)

restore_full() {
    local dir="$1" empty
    verify "$dir"
    maintenance
    empty="$(sql -Atc "SELECT NOT EXISTS (
        SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname !~ '^pg_'
    )" < /dev/null)"
    [[ "$empty" == t ]] || die "Restore requires an empty database. Use a new Compose project."
    uploads sh -ec 'test -z "$(ls -A)"' < /dev/null || die "Restore requires an empty uploads volume."
    confirm "Restore database and uploads to this empty project? Existing .env will be kept."
    restore_db "$dir/database.sql.gz"
    uploads tar -xzf - --no-same-owner < "$dir/uploads.tar.gz"
    echo "Restored database and uploads. Run ./scripts/install.sh and check grants and attachments."
}

case "${1:-backup}" in
    backup|--db-only) database_backup ;;
    --full) full_backup ;;
    --verify) verify "${2:?Specify a full snapshot directory}" ;;
    --restore)
        file="${2:?Specify a full snapshot directory or a .sql.gz dump}"
        if [[ -d "$file" ]]; then
            restore_full "$file"
        else
            [[ -f "$file" ]] || die "Missing dump: $file"
            gzip -t "$file"
            confirm "Overwrite current database ONLY? Stop writes and back up first."
            restore_db "$file"
            echo "Database restored. Reapply read-only grants before use."
        fi ;;
    *) die "Usage: $0 [--db-only | --full | --verify DIR | --restore DIR_OR_SQL_GZ]" ;;
esac
