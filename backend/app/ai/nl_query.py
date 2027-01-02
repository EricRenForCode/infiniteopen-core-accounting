"""AI Natural Language → SQL Query with security measures (§4, §3.12)."""

import json
import re
import time
import uuid as _uuid
from datetime import date

import sqlparse
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.llm_client import invoke_structured
from app.core.errors import (
    AIGenerationFailedError,
    AIInvalidResponseError,
    ReadOnlyViolationError,
)
from app.schemas.period import AIQueryResponse


def validate_readonly_sql(sql: str) -> str:
    """Validate that SQL contains only SELECT statements and enforce LIMIT.

    Args:
        sql: Raw SQL string from LLM.

    Returns:
        Validated SQL string (with LIMIT appended if missing).

    Raises:
        ReadOnlyViolationError: If any non-SELECT statement is detected.
    """
    parsed = sqlparse.parse(sql)

    for stmt in parsed:
        if stmt.get_type() != "SELECT":
            raise ReadOnlyViolationError(stmt.get_type())

    if "LIMIT" not in sql.upper():
        sql = sql.rstrip(";").rstrip() + " LIMIT 1000"

    return sql


def extract_sql_from_llm_response(raw_response: str) -> str:
    """Extract SQL from DeepSeek JSON mode response or legacy bare SQL."""
    sql = raw_response.strip()
    if sql.startswith("```"):
        sql = sql.split("\n", 1)[1] if "\n" in sql else sql[3:]
        if sql.endswith("```"):
            sql = sql[:-3]
        sql = sql.strip()

    try:
        parsed = json.loads(sql)
        if isinstance(parsed, dict):
            sql = str(parsed.get("sql") or parsed.get("query") or "")
    except json.JSONDecodeError:
        pass

    sql = sql.strip()
    if sql.startswith("```"):
        sql = sql.split("\n", 1)[1] if "\n" in sql else sql[3:]
        if sql.endswith("```"):
            sql = sql[:-3]
        sql = sql.strip()

    if not sql:
        raise AIInvalidResponseError("missing sql field")
    return sql


def get_db_schema_summary() -> str:
    """Build a concise schema summary for the LLM prompt."""
    return """
Tables (PostgreSQL):
- monthly_income (year, month, revenue, net_profit) — supplied by the server, one row per accounting month
- accounts (id, code, name, parent_id, level, type, dc_type, is_cash, aux_types, is_quantity, is_enabled)
- vouchers (id, voucher_no, date, period_id, attachments, status, creator_id, auditor_id, posted_at, source, deleted_at)
- voucher_entries (id, voucher_id, account_id, row_number, summary, debit_amount, credit_amount, quantity, price)
- entry_auxiliaries (id, entry_id, aux_type, department_id, individual_id, counterparty_id, project_id)
- departments (id, code, name, is_enabled)
- individuals (id, code, name, is_enabled)
- counterparties (id, code, name, is_enabled)
- projects (id, code, name, is_enabled)
- periods (id, year, month, status)
- account_balances (id, period_id, account_id, opening_debit, opening_credit, current_debit, current_credit, closing_debit, closing_credit)
- carry_forwards (id, period_id, template_id, voucher_id, from_account_id, to_account_id, amount)
- carry_templates (id, name, description, rules, sort_order, is_enabled)
- users (id, username, display_name, role_id, is_enabled)
- roles (id, name, permissions)
- audit_logs (id, user_id, action, resource_type, resource_id, created_at)
- cash_journals (id, date, period_id, voucher_id, account_id, summary, debit, credit, balance)
- bank_journals (id, date, period_id, voucher_id, account_id, summary, debit, credit, balance)
- fixed_assets (id, code, name, category, purchase_date, purchase_amount, salvage_value, useful_life_months, depreciation_method, monthly_depreciation, accumulated_depreciation, net_value, status, dept_id)
- refresh_tokens (id, user_id, token_hash, expires_at, revoked_at)

All monetary amounts are NUMERIC(18,2). All IDs are UUID.
accounts.type values: asset, liability, equity, revenue, expense (not profit_loss).
accounts.dc_type values: D (debit-normal), C (credit-normal).
Always use monthly_income.net_profit for net profit (净利润) and monthly_income.revenue for operating revenue (营业收入).
These match the income statement: expenses already reduce profit and P&L closing entries and their reversals are excluded.
Never calculate these totals from vouchers, raw balances or account codes. Do not define monthly_income yourself.
Example for April 2026: SELECT revenue AS "营业收入", net_profit AS "净利润" FROM monthly_income WHERE year = 2026 AND month = 4 LIMIT 1
For a quarter, year or range, SUM(net_profit) across the requested months. Use year AND month when selecting a single month.
For ledger detail include status IN ('posted', 'reversed') AND deleted_at IS NULL so reversals offset the original.
voucher_entries.debit_amount and credit_amount are XOR (exactly one > 0 per row).
vouchers.deleted_at IS NULL means the voucher is active (not soft-deleted).
vouchers.status values: draft, submitted, rejected, audited, posted, reversed.
"""


def _uses_monthly_income(question: str, sql: str) -> bool:
    """Reject ad hoc profit sums that can include closing entries."""
    identifiers = {
        value.strip('"').casefold()
        for kind, value in sqlparse.lexer.tokenize(sql)
        if kind in sqlparse.tokens.Name or kind is sqlparse.tokens.String.Symbol
    }
    asks_profit = re.search(r"净利润|\bnet[\s_]+(?:profit|income)\b", question, re.I)
    if asks_profit or identifiers & {"net_profit", "净利润"}:
        uses_profit = {"monthly_income", "net_profit"} <= identifiers
        if not uses_profit or identifiers & {"voucher_entries", "account_balances"}:
            raise AIInvalidResponseError("净利润须使用利润表的 monthly_income.net_profit，请重新提问")
    return "monthly_income" in identifiers


CONVERSATION_TTL = 1800  # 30 min sliding window per conversation
CONVERSATION_MAX_TURNS = 5  # prior turns included in the prompt


async def _load_conversation(conversation_id: _uuid.UUID | None) -> list[dict]:
    """Load prior (question, sql) turns for a conversation (may be empty)."""
    if conversation_id is None:
        return []
    from app.core.cache import cache_get_json

    history = await cache_get_json(f"nlq:conv:{conversation_id}")
    return history if isinstance(history, list) else []


async def _store_conversation(
    conversation_id: _uuid.UUID, history: list[dict], question: str, sql: str
) -> None:
    """Append this turn and persist with a sliding TTL (best-effort)."""
    from app.core.cache import cache_set_json

    history = (history + [{"question": question, "sql": sql}])[
        -CONVERSATION_MAX_TURNS:
    ]
    await cache_set_json(f"nlq:conv:{conversation_id}", history, CONVERSATION_TTL)


async def execute_nl_query(
    question: str,
    conversation_id: _uuid.UUID | None,
    ai_db: AsyncSession,
) -> AIQueryResponse:
    """Execute a natural language query against the AI read-only database.

    Full security: ai_readonly DB, sqlparse SELECT check, forced LIMIT, 5s timeout.
    Follow-up questions: prior turns for the same conversation_id are stored
    in Redis (30 min TTL) and included in the prompt, so 连续追问 like
    "那上个月呢" resolves against earlier context.
    """
    # 1. Get schema info + prior conversation turns
    schema = get_db_schema_summary()
    history = await _load_conversation(conversation_id)
    history_block = ""
    if history:
        turns = "\n".join(
            f"- Q: {h['question']}\n  SQL: {h['sql']}" for h in history
        )
        history_block = f"""
Previous turns in this conversation (use them to resolve follow-up references):
{turns}
"""

    # 2. Build prompt
    today = date.today()
    prompt = f"""You are a safe PostgreSQL query generator. Only generate SELECT statements.

Today's date is {today.isoformat()} (year {today.year}).

Database Schema:
{schema}
{history_block}
Question: {question}

Instructions:
- Generate a single SELECT query that answers the question
- Resolve relative or 2-digit year references (e.g. "26年4月", "今年", "上个月")
  against today's date above — do not guess a year from training data
- Use proper JOINs and aggregations as needed
- Use LIMIT in your query
- All UUID columns are stored as UUID type
- Use COALESCE for nullable sums
- Return JSON only, in this exact shape: {{"sql": "SELECT ..."}}
"""

    # 3. Call LLM. DeepSeek JSON mode returns a JSON object; keep a fallback
    # for providers or tests that still return a bare SQL string.
    raw_response = await invoke_structured(prompt)
    sql = extract_sql_from_llm_response(raw_response)

    # 4. Validate SQL (CRITICAL SECURITY)
    sql = validate_readonly_sql(sql)
    if _uses_monthly_income(question, sql):
        from app.api.v1.reports import monthly_income

        # A comparison may have its own WITH clause. Nest it inside the report query.
        query = text(sql.removesuffix(";")).columns().subquery()
        statement = select("*").select_from(query).add_cte(monthly_income())
        display_sql = str(statement.compile(ai_db.get_bind(), compile_kwargs={"literal_binds": True}))
    else:
        statement = text(sql)
        display_sql = sql

    # 5. Execute on ai_readonly DB. LLM-generated SQL can always fail at
    # runtime (bad column, dialect mismatch, timeout) — surface a clean
    # AI error instead of an unhandled 500.
    start_time = time.monotonic()
    try:
        result = await ai_db.execute(statement)
    except SQLAlchemyError as e:
        # Leave the session clean — a failed statement otherwise poisons
        # the connection's transaction for subsequent requests.
        await ai_db.rollback()
        raise AIGenerationFailedError(
            f"生成的 SQL 执行失败: {type(e).__name__}"
        ) from e
    elapsed_ms = int((time.monotonic() - start_time) * 1000)

    columns = list(result.keys())
    rows_data = [list(row) for row in result.fetchall()]

    conv_id = conversation_id or _uuid.uuid4()
    # Keep the model's short query in history, but show the executable SQL to the user.
    await _store_conversation(conv_id, history, question, sql)

    return AIQueryResponse(
        conversation_id=conv_id,
        question=question,
        sql=display_sql,
        columns=columns,
        rows=rows_data,
        row_count=len(rows_data),
        execution_time_ms=elapsed_ms,
    )
