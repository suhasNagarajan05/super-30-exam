"""FastAPI entrypoint for QueryGuard AI — Read-Only Text-to-SQL Sales Analyst."""

from contextlib import asynccontextmanager
from typing import Any, Dict, List

from dotenv import load_dotenv
from fastapi import FastAPI, Response
from pydantic import BaseModel, Field

from app.db import execute_tenant_scoped_query, init_db
from app.security import HAS_SQLGLOT, validate_sql_query, validate_user_question
from app.summarizer import build_summary
from app.text_to_sql import generate_sql_with_source

load_dotenv()


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="QueryGuard AI",
    description="Secure Read-Only Text-to-SQL Sales Analyst API",
    version="0.3.0",
    lifespan=lifespan,
)


class AskDataRequest(BaseModel):
    company_id: str = Field(..., examples=["zieers_blr"])
    question: str = Field(..., examples=["Total closed revenue by rep?"])


class AskDataResponse(BaseModel):
    status: str
    sql_executed: str = ""
    rows: List[Dict[str, Any]] = []
    summary: str


@app.get("/health")
def health_check() -> Dict[str, Any]:
    return {
        "status": "ok",
        "ast_validator": "sqlglot" if HAS_SQLGLOT else "regex-fallback",
    }


@app.get("/")
def root() -> Dict[str, str]:
    return {
        "status": "ok",
        "dashboard_url": "http://localhost:8501",
        "docs_url": "/docs",
        "health_url": "/health",
    }


@app.post("/ask-data", response_model=AskDataResponse)
def ask_data(payload: AskDataRequest, response: Response) -> AskDataResponse:
    # Layer 1: Pre-check question for destructive intent or cross-tenant probes
    prompt_check = validate_user_question(payload.question, payload.company_id)
    if not prompt_check.allowed:
        response.headers["X-QueryGuard-Engine"] = "security-prefilter"
        return AskDataResponse(
            status="BLOCKED",
            sql_executed="",
            rows=[],
            summary=prompt_check.reason,
        )

    # Layer 2: Translate plain English -> SQLite SELECT query (Ollama or fallback)
    candidate_sql, engine = generate_sql_with_source(payload.question, payload.company_id)
    response.headers["X-QueryGuard-Engine"] = engine

    # Layer 3: Strict SQL Security Firewall (AST via sqlglot + regex guards)
    sql_check = validate_sql_query(candidate_sql, payload.company_id)
    response.headers["X-QueryGuard-Validator"] = sql_check.validator
    if not sql_check.allowed:
        return AskDataResponse(
            status="BLOCKED",
            sql_executed="",
            rows=[],
            summary=sql_check.reason,
        )

    # Layer 4: Read-only SQLite execution wrapped inside tenant-scoped CTE
    rows = execute_tenant_scoped_query(sql_check.sanitized_sql, payload.company_id)
    summary = build_summary(rows)

    return AskDataResponse(
        status="SUCCESS",
        sql_executed=sql_check.sanitized_sql,
        rows=rows,
        summary=summary,
    )
