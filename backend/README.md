# Core Accounting — Backend

Enterprise-grade Chinese accounting system API built with FastAPI.

生产环境一键部署见仓库根目录 [README](../README.md#生产部署)（`./scripts/install.sh`）。下文是本机开发。

## Tech Stack

- **Framework:** FastAPI 0.111 + Uvicorn (ASGI)
- **Language:** Python 3.11+
- **Database:** PostgreSQL 15 (asyncpg driver, SQLAlchemy 2.0 async ORM)
- **Cache / Queue:** Redis 7, Celery 5
- **Auth:** JWT (access + refresh tokens), RBAC with 3 roles
- **AI:** DeepSeek API via LangChain ChatDeepSeek (voucher generation, NL query, report interpretation)
- **Migrations:** Alembic (async)

## Prerequisites

- Python 3.11+
- [uv](https://docs.astral.sh/uv/) (Python package/venv manager)
- PostgreSQL 15
- Redis 7
- (Optional) Docker & Docker Compose

## Quick Start

Follow the [local development steps](../README.md#本地开发启动) for initial setup and the AI read-only grants. The commands below assume a new checkout and a separate development database.

```bash
# From the repository root. Keep any existing backend/.env.
test -f backend/.env || cp backend/.env.example backend/.env
docker compose -p core-accounting-dev up -d --wait db redis
cd backend
# Replace JWT_SECRET and the accounting_ro password in .env first.
uv sync --extra dev
uv run alembic upgrade head
uv run python seed.py
uv run uvicorn app.main:app --reload --port 8000
```

The host connects to PostgreSQL at `127.0.0.1:5433` and Redis at `127.0.0.1:6380`. The container ports `5432` and `6379` are internal. Use `accounting_ro` for `AI_READONLY_DATABASE_URL`. Never use the database owner for the read-only connection.

Open [Swagger UI](http://localhost:8000/docs), [ReDoc](http://localhost:8000/redoc) or [health](http://localhost:8000/api/v1/health). Start the web client separately using the [frontend instructions](../frontend/README.md). For the complete production stack follow the [deployment guide](../document/deployment-guide.md).

## Invoice batch worker

For [invoice batches](../document/invoice-batches.md), check the [three opt-in settings](../document/deployment-guide.md#启用发票批量制单) in `backend/.env`. Run the worker from the same directory as the API, using the same PostgreSQL, Redis and uploads directory. A worker without the periodic dispatcher will not pick up newly queued batches. Production Compose already starts both.

```bash
schedule_dir=$(mktemp -d)
uv run celery -A app.tasks:celery_app worker --beat --schedule="$schedule_dir/ca-beat" --loglevel=info --concurrency=2
```

## Project Structure

```
backend/
├── alembic/              # Database migrations
├── app/
│   ├── ai/               # AI/LLM modules (voucher gen, NL query, reports)
│   ├── api/v1/           # API route handlers (auth, vouchers, accounts, etc.)
│   ├── core/             # Database, middleware, security, errors, audit
│   ├── models/           # SQLAlchemy ORM models
│   ├── tasks/            # Celery worker and invoice job dispatch
│   ├── schemas/          # Pydantic request/response schemas
│   ├── config.py         # App settings (pydantic-settings)
│   └── main.py           # FastAPI app entry point
├── .env.example          # Environment variable template
├── alembic.ini           # Alembic config
├── Dockerfile            # Multi-stage Docker build
├── requirements.txt      # Pinned Python dependencies
└── pyproject.toml        # Project metadata & flexible deps
```

## API Endpoints (Overview)

| Group | Prefix | Description |
|---|---|---|
| Auth | `/api/v1/auth` | Login, refresh, logout, current user |
| Vouchers | `/api/v1/vouchers` | CRUD, audit, post, reverse, import/export |
| Accounts | `/api/v1/accounts` | Chart of accounts tree |
| Reports | `/api/v1/reports` | Trial balance, general ledger, statements |
| Periods | `/api/v1/periods` | Period open/close, carry-forward |
| AI | `/api/v1/ai` | Smart voucher, NL query, report interpretation |
| Invoice batches | `/api/v1/invoice-batches` | Upload, analysis, business rules, review, preview and confirmed draft receipts |
| Admin | `/api/v1/admin` | Users, roles, audit logs |
| Health | `/api/v1/health` | DB + Redis connectivity check |

## Creating the initial admin user

`uv run python seed.py` initializes roles, the administrator and reference accounts. Only the local development setup uses `admin / admin123`. The production installer generates a unique password and runs migrations and seeding on startup. Re-running the installer preserves existing admin credentials.

## Useful Commands

```bash
# Create a new migration
uv run alembic revision --autogenerate -m "description"

# Run tests
uv run pytest

# Run with coverage
uv run pytest --cov=app
```

### 财务回归测试（PostgreSQL）

参见[根目录开发检查](../README.md#开发检查)。测试使用 `CA_TEST_POSTGRES_URL` 指向 `ca_test_*` 专用数据库。每个用例会创建独立 schema、执行迁移，结束时删除该 schema。未设置时默认使用 SQLite。
