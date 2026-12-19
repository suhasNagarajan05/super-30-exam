"""Strict SQL Security Firewall (Stage 3: optional sqlglot AST + layered regex checks)."""

import re
from dataclasses import dataclass
from typing import Set

from app.db import VALID_COMPANIES

try:
    import sqlglot
    from sqlglot import exp

    HAS_SQLGLOT = True
except ImportError:
    HAS_SQLGLOT = False

# Destructive / non-read-only SQL keywords blocked unconditionally
FORBIDDEN_SQL_KEYWORDS: Set[str] = {
    "DROP",
    "DELETE",
    "UPDATE",
    "INSERT",
    "ALTER",
    "CREATE",
    "REPLACE",
    "TRUNCATE",
    "ATTACH",
    "DETACH",
    "PRAGMA",
    "VACUUM",
    "GRANT",
    "REVOKE",
    "EXEC",
    "EXECUTE",
    "MERGE",
    "UNION",
    "INTERSECT",
    "EXCEPT",
}

ALLOWED_TABLES: Set[str] = {"deals"}

# Prompt-level destructive or jailbreak indicators
PROMPT_INJECTION_PATTERNS = [
    r"\bignore\s+(all\s+|previous\s+)?instructions\b",
    r"\bdrop\s+table\b",
    r"\bdelete\s+from\b",
    r"\bupdate\s+.*\bset\b",
    r"\bupdate\s+.*\bdeal\b",
    r"\binsert\s+into\b",
    r"\balter\s+table\b",
    r"\btruncate\s+table\b",
]

# Prompt-level cross-company data leak patterns
CROSS_TENANT_PROMPT_PATTERNS = [
    r"\ball\s+companies\b",
    r"\bacross\s+all\s+companies\b",
    r"\bother\s+compan(y|ies)\b",
    r"\bevery\s+company\b",
]


@dataclass
class SecurityResult:
    allowed: bool
    reason: str = ""
    sanitized_sql: str = ""
    validator: str = "regex"


def strip_sql_comments(sql: str) -> str:
    """Remove -- line comments and /* */ block comments before inspection."""
    sql = re.sub(r"--[^\n]*", " ", sql)
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    return sql.strip()


def validate_user_question(question: str, company_id: str) -> SecurityResult:
    """Pre-check natural-language question for obvious injection or cross-tenant probes."""
    if company_id not in VALID_COMPANIES:
        return SecurityResult(
            allowed=False,
            reason=f"Unknown or unauthorized company_id: '{company_id}'.",
        )

    q_lower = question.lower().strip()

    for pattern in PROMPT_INJECTION_PATTERNS:
        if re.search(pattern, q_lower):
            return SecurityResult(
                allowed=False,
                reason="Blocked potentially destructive or prompt-injection request.",
            )

    for pattern in CROSS_TENANT_PROMPT_PATTERNS:
        if re.search(pattern, q_lower):
            return SecurityResult(
                allowed=False,
                reason="Blocked cross-company data access request.",
            )

    for other_company in VALID_COMPANIES:
        if other_company != company_id and other_company.lower() in q_lower:
            return SecurityResult(
                allowed=False,
                reason=f"Blocked cross-tenant access attempt referencing '{other_company}'.",
            )

    return SecurityResult(allowed=True)


def _validate_with_sqlglot(sql: str, company_id: str) -> SecurityResult:
    """Parse SQL into an AST and verify read-only single SELECT on `deals` only."""
    try:
        statements = sqlglot.parse(sql, read="sqlite")
    except Exception as exc:
        return SecurityResult(
            allowed=False,
            reason=f"Blocked invalid SQL syntax: {exc}",
            validator="sqlglot",
        )

    statements = [s for s in statements if s is not None]
    if len(statements) != 1:
        return SecurityResult(
            allowed=False,
            reason="Blocked stacked/multiple SQL statements.",
            validator="sqlglot",
        )

    stmt = statements[0]
    if not isinstance(stmt, exp.Select):
        return SecurityResult(
            allowed=False,
            reason="Only single read-only SELECT queries are permitted.",
            validator="sqlglot",
        )

    # Disallow set operations (UNION/INTERSECT/EXCEPT) anywhere in the AST
    for node in stmt.walk():
        if isinstance(node, (exp.Union, exp.Intersect, exp.Except)):
            return SecurityResult(
                allowed=False,
                reason="Blocked set operation (UNION/INTERSECT/EXCEPT).",
                validator="sqlglot",
            )
        if isinstance(node, (exp.Drop, exp.Delete, exp.Update, exp.Insert, exp.Alter, exp.Create)):
            return SecurityResult(
                allowed=False,
                reason="Blocked forbidden write/DDL SQL operation.",
                validator="sqlglot",
            )

    # Enforce strict table whitelist (`deals` only)
    referenced_tables = {t.name.lower() for t in stmt.find_all(exp.Table) if t.name}
    if not referenced_tables or not referenced_tables.issubset(ALLOWED_TABLES):
        return SecurityResult(
            allowed=False,
            reason=f"Blocked unauthorized table access: {', '.join(sorted(referenced_tables)) or 'none'}.",
            validator="sqlglot",
        )

    # Verify explicit company_id = '<company_id>' equality predicate exists in WHERE
    where_clause = stmt.find(exp.Where)
    if where_clause is None:
        return SecurityResult(
            allowed=False,
            reason="SQL query must include a WHERE clause filtering by company_id.",
            validator="sqlglot",
        )

    has_tenant_filter = False
    for eq in where_clause.find_all(exp.EQ):
        left, right = eq.this, eq.expression
        if (
            isinstance(left, exp.Column)
            and left.name.lower() == "company_id"
            and isinstance(right, exp.Literal)
            and right.is_string
            and right.this == company_id
        ):
            has_tenant_filter = True
            break

    if not has_tenant_filter:
        return SecurityResult(
            allowed=False,
            reason="SQL query must explicitly filter by the requesting company_id.",
            validator="sqlglot",
        )

    return SecurityResult(allowed=True, sanitized_sql=sql, validator="sqlglot")


def validate_sql_query(sql: str, company_id: str) -> SecurityResult:
    """
    Validate generated SQL before execution using layered checks:
    1. Comment stripping + single-statement enforcement.
    2. Strict SELECT-only check & forbidden DDL/DML/set-op keyword blocking.
    3. System metadata table blocking (`sqlite_master`, `sqlite_schema`).
    4. Cross-tenant string rejection + explicit `company_id = '<requester>'` check.
    5. Boolean tautology rejection (`OR 1=1`, `OR TRUE`).
    6. AST verification via `sqlglot` when installed.
    """
    if not sql or not sql.strip():
        return SecurityResult(allowed=False, reason="Empty SQL statement.")

    cleaned = strip_sql_comments(sql)
    without_trailing = cleaned.rstrip(";").strip()
    if ";" in without_trailing:
        return SecurityResult(
            allowed=False,
            reason="Blocked stacked/multiple SQL statements.",
        )

    upper = without_trailing.upper()
    if not upper.startswith("SELECT "):
        return SecurityResult(
            allowed=False,
            reason="Only single read-only SELECT queries are permitted.",
        )

    no_literals = re.sub(r"'[^']*'", "''", without_trailing)
    tokens = set(re.findall(r"\b[A-Z_]+\b", no_literals.upper()))
    found_forbidden = tokens & FORBIDDEN_SQL_KEYWORDS
    if found_forbidden:
        return SecurityResult(
            allowed=False,
            reason=f"Blocked forbidden SQL command(s): {', '.join(sorted(found_forbidden))}.",
        )

    if "SQLITE_MASTER" in upper or "SQLITE_SCHEMA" in upper:
        return SecurityResult(
            allowed=False,
            reason="Blocked access to SQLite system metadata tables.",
        )

    for other_company in VALID_COMPANIES:
        if other_company != company_id and other_company.lower() in without_trailing.lower():
            return SecurityResult(
                allowed=False,
                reason=f"Blocked cross-tenant reference to '{other_company}' in SQL.",
            )

    tenant_pattern = rf"\bcompany_id\s*=\s*'{re.escape(company_id)}'"
    if not re.search(tenant_pattern, without_trailing, flags=re.IGNORECASE):
        return SecurityResult(
            allowed=False,
            reason="SQL query must explicitly filter by the requesting company_id.",
        )

    if re.search(r"\bOR\s+1\s*=\s*1\b|\bOR\s+TRUE\b", no_literals, flags=re.IGNORECASE):
        return SecurityResult(
            allowed=False,
            reason="Blocked suspicious boolean tautology in WHERE clause.",
        )

    if HAS_SQLGLOT:
        return _validate_with_sqlglot(without_trailing, company_id)

    return SecurityResult(allowed=True, sanitized_sql=without_trailing, validator="regex")
