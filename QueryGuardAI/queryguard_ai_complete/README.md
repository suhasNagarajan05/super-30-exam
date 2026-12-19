# QueryGuard AI — Read-Only Text-to-SQL Sales Analyst (Complete Stage 1–3)

Secure FastAPI + SQLite + local Ollama backend with **4-layer defense-in-depth**, optional `sqlglot` AST validation, and a Streamlit evaluation dashboard.

## Architecture
1. **Prompt Pre-Filter (`app/security.py`)**: Blocks obvious destructive/jailbreak phrases and explicit cross-tenant probes before calling the model.
2. **Local Open-Source Text-to-SQL (`app/text_to_sql.py`)**: Calls **Ollama** (`http://localhost:11434/api/generate`, default model `qwen2.5-coder:3b`) — 100% free, offline, and zero rate limits. Automatically falls back to deterministic rule-based SQL if Ollama isn't running.
3. **Strict SQL Security Firewall (`app/security.py`)**: Strips SQL comments, rejects multi-statement semicolons, blocks DDL/DML & `UNION`/`INTERSECT`/`EXCEPT`, rejects `OR 1=1` tautologies and `sqlite_master`, enforces an explicit `company_id = '<requester>'` filter, and performs AST verification via `sqlglot` when installed.
4. **Read-Only Database Layer (`app/db.py`)**: Opens SQLite with `?mode=ro` + `PRAGMA query_only = ON`, and wraps every query in a parameterized tenant-scoped CTE (`WITH scoped_deals AS (SELECT ... FROM deals WHERE company_id = ?)`).

## Quick Start

```bash
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env

# Run all Stage 1-3 verification tests
python3 -m tests.test_api

# Start the API server on http://localhost:8000
uvicorn app.main:app --reload --port 8000
```

## Enable Free Local Open-Source LLM (Ollama)
```bash
# Install from https://ollama.com, then pull a lightweight coding/SQL model:
ollama pull qwen2.5-coder:3b
ollama run qwen2.5-coder:3b   # verify it starts cleanly, then exit with /bye
```
With Ollama running in the background, `/ask-data` automatically uses it (check response header `X-QueryGuard-Engine: ollama`).

## Optional Streamlit Demo UI
In a second terminal (while FastAPI runs on port 8000):
```bash
streamlit run streamlit_app.py
```

## Render Deployment Note
- The **FastAPI backend + SQLite** fits comfortably on Render's free tier (`0.1 CPU / 512 MB RAM`), using `uvicorn app.main:app --host 0.0.0.0 --port $PORT`.
- **Ollama / open-source LLMs** require more RAM than Render's 512 MB free tier, so for this laptop evaluation keep Ollama running locally.
