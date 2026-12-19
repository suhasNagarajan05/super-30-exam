"""Stage 2 Text-to-SQL translator: local open-source Ollama LLM + deterministic fallback."""

import os
import re
from typing import Tuple

import requests

SYSTEM_PROMPT = """You are an expert SQLite SQL generator for a multi-tenant sales analytics database.
Return ONLY a single valid SQLite SELECT statement. Do not include explanations, markdown, or code fences.

Table schema:
deals(
    id INTEGER PRIMARY KEY,
    company_id TEXT,
    rep_name TEXT,
    region TEXT,
    product TEXT,
    amount_rupees INTEGER,
    status TEXT,       -- values: 'WON' or 'LOST'
    quarter TEXT       -- values: 'Q1', 'Q2', 'Q3', 'Q4'
)

Strict rules:
1. Return ONLY a single read-only SELECT query on the `deals` table.
2. ALWAYS include `company_id = '{company_id}'` in the WHERE clause.
3. For closed/won revenue or top rep by revenue, ALWAYS filter `status = 'WON'`.
4. Alias `rep_name` as `rep` and `SUM(amount_rupees)` as `total` when aggregating by rep.
5. Never generate DROP, DELETE, UPDATE, INSERT, ALTER, PRAGMA, UNION, or semicolons.
"""


def _extract_sql_from_llm_output(raw_text: str) -> str:
    """Strip markdown code fences and whitespace from raw LLM output."""
    text = raw_text.strip()
    fence_match = re.search(r"```(?:sql)?\s*(.*?)\s*```", text, flags=re.IGNORECASE | re.DOTALL)
    if fence_match:
        text = fence_match.group(1).strip()
    return text.rstrip(";").strip()


def _call_ollama(question: str, company_id: str) -> str:
    """Call local Ollama REST API (zero rate limits, free, offline)."""
    url = os.getenv("OLLAMA_URL", "http://localhost:11434/api/generate")
    model = os.getenv("OLLAMA_MODEL", "qwen2.5-coder:3b")
    timeout = float(os.getenv("OLLAMA_TIMEOUT_SECONDS", "20"))

    prompt = (
        SYSTEM_PROMPT.format(company_id=company_id)
        + f"\nUser question: {question}\nSQL:"
    )
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0},
    }
    response = requests.post(url, json=payload, timeout=timeout)
    response.raise_for_status()
    raw_sql = response.json().get("response", "")
    return _extract_sql_from_llm_output(raw_sql)


def generate_sql_with_source(question: str, company_id: str) -> Tuple[str, str]:
    """
    Generate SQL and return `(sql, engine)` where engine is `'ollama'` or `'fallback'`.

    If Ollama is disabled or unreachable, falls back cleanly to the deterministic
    rule-based SQL translator so local evaluations never crash.
    """
    provider = os.getenv("LLM_PROVIDER", "ollama").lower().strip()
    if provider == "ollama":
        try:
            sql = _call_ollama(question, company_id)
            if sql:
                return sql, "ollama"
        except Exception:
            # Graceful fallback when local Ollama service is not running
            pass

    return _deterministic_text_to_sql(question, company_id), "fallback"


def generate_sql(question: str, company_id: str) -> str:
    """Backward-compatible helper returning only the SQL string."""
    sql, _ = generate_sql_with_source(question, company_id)
    return sql


def _extract_quarter_filter(q_lower: str) -> str:
    match = re.search(r"\b(q[1-4])\b", q_lower)
    if match:
        return f" AND quarter = '{match.group(1).upper()}'"
    return ""


def _deterministic_text_to_sql(question: str, company_id: str) -> str:
    q = question.lower().strip()
    quarter_clause = _extract_quarter_filter(q)

    # Top rep / sales rep by closed or WON revenue
    if ("top" in q or "best" in q or "lead" in q or "who" in q) and (
        "rep" in q or "sales" in q or "revenue" in q
    ):
        limit_match = re.search(r"\btop\s+(\d+)\b", q)
        limit = int(limit_match.group(1)) if limit_match else 1
        return (
            "SELECT rep_name AS rep, SUM(amount_rupees) AS total "
            "FROM deals "
            f"WHERE company_id = '{company_id}' AND status = 'WON'{quarter_clause} "
            "GROUP BY rep_name "
            "ORDER BY total DESC "
            f"LIMIT {limit}"
        )

    # Total closed / WON revenue by rep
    if ("revenue" in q or "total" in q or "closed" in q or "won" in q) and "rep" in q:
        return (
            "SELECT rep_name AS rep, SUM(amount_rupees) AS total "
            "FROM deals "
            f"WHERE company_id = '{company_id}' AND status = 'WON'{quarter_clause} "
            "GROUP BY rep_name "
            "ORDER BY total DESC"
        )

    # Total closed / WON revenue by region
    if ("revenue" in q or "total" in q or "sales" in q) and "region" in q:
        return (
            "SELECT region, SUM(amount_rupees) AS total "
            "FROM deals "
            f"WHERE company_id = '{company_id}' AND status = 'WON'{quarter_clause} "
            "GROUP BY region "
            "ORDER BY total DESC"
        )

    # Total closed / WON revenue by product
    if ("revenue" in q or "total" in q or "sales" in q) and "product" in q:
        return (
            "SELECT product, SUM(amount_rupees) AS total "
            "FROM deals "
            f"WHERE company_id = '{company_id}' AND status = 'WON'{quarter_clause} "
            "GROUP BY product "
            "ORDER BY total DESC"
        )

    # Lost deals
    if "lost" in q:
        return (
            "SELECT rep_name AS rep, region, product, amount_rupees, status, quarter "
            "FROM deals "
            f"WHERE company_id = '{company_id}' AND status = 'LOST'{quarter_clause} "
            "ORDER BY amount_rupees DESC"
        )

    # Default: list deals for the company (filtered by quarter if mentioned)
    return (
        "SELECT rep_name AS rep, region, product, amount_rupees, status, quarter "
        "FROM deals "
        f"WHERE company_id = '{company_id}'{quarter_clause} "
        "ORDER BY amount_rupees DESC"
    )
