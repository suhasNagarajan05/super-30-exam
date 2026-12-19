"""SQLite database setup, seeding, and read-only query execution."""

from pathlib import Path
import math
import sqlite3
from typing import Any, Dict, List, Tuple

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "sales.db"

SEED_DEALS: List[Tuple[str, str, str, str, int, str, str]] = [
    # Company 1: zieers_blr
    ("zieers_blr", "Aarav", "South", "AI Suite", 300000, "WON", "Q1"),
    ("zieers_blr", "Aarav", "South", "Cloud Ops", 150000, "WON", "Q2"),
    ("zieers_blr", "Divya", "West", "AI Suite", 500000, "LOST", "Q1"),
    ("zieers_blr", "Karthik", "North", "Voice Bot", 250000, "WON", "Q1"),
    # Company 2: nexa_retail
    ("nexa_retail", "Rohan", "Metro", "POS Pro", 950000, "WON", "Q1"),
    ("nexa_retail", "Sneha", "Metro", "CRM Lite", 400000, "WON", "Q1"),
    # Company 3: lumen_tech
    ("lumen_tech", "Isha", "East", "AI Suite", 420000, "WON", "Q1"),
    ("lumen_tech", "Arjun", "West", "Cloud Ops", 300000, "WON", "Q1"),
    ("lumen_tech", "Isha", "East", "Cloud Ops", 180000, "WON", "Q2"),
    ("lumen_tech", "Meera", "South", "Voice Bot", 275000, "WON", "Q2"),
    ("lumen_tech", "Arjun", "West", "AI Suite", 600000, "LOST", "Q2"),
    ("lumen_tech", "Dev", "North", "Data Hub", 520000, "WON", "Q3"),
    ("lumen_tech", "Meera", "South", "Voice Bot", 350000, "LOST", "Q3"),
    ("lumen_tech", "Isha", "East", "Data Hub", 200000, "WON", "Q4"),
]

VALID_COMPANIES = {"zieers_blr", "nexa_retail", "lumen_tech"}


class _StandardDeviation:
    def __init__(self, sample: bool = False) -> None:
        self.sample = sample
        self.count = 0
        self.mean = 0.0
        self.sum_squared_differences = 0.0

    def step(self, value: float) -> None:
        if value is None:
            return
        self.count += 1
        difference = value - self.mean
        self.mean += difference / self.count
        self.sum_squared_differences += difference * (value - self.mean)

    def finalize(self) -> float | None:
        denominator = self.count - 1 if self.sample else self.count
        if denominator <= 0:
            return None
        return math.sqrt(self.sum_squared_differences / denominator)


def init_db(db_path: Path = DEFAULT_DB_PATH) -> Path:
    """Create the deals table and insert any missing demo seed rows."""
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS deals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                rep_name TEXT NOT NULL,
                region TEXT NOT NULL,
                product TEXT NOT NULL,
                amount_rupees INTEGER NOT NULL,
                status TEXT NOT NULL,
                quarter TEXT NOT NULL
            )
            """
        )
        existing_deals = {
            tuple(row)
            for row in conn.execute(
                """
                SELECT company_id, rep_name, region, product, amount_rupees, status, quarter
                FROM deals
                """
            )
        }
        missing_deals = []
        for deal in SEED_DEALS:
            if deal not in existing_deals:
                missing_deals.append(deal)
                existing_deals.add(deal)
        if missing_deals:
            conn.executemany(
                """
                INSERT INTO deals (company_id, rep_name, region, product, amount_rupees, status, quarter)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                missing_deals,
            )
            conn.commit()
    finally:
        conn.close()
    return db_path


def get_read_only_connection(db_path: Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open SQLite in strict read-only URI mode with query_only pragma enabled."""
    db_path = Path(db_path).resolve()
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.create_aggregate("STDDEV", 1, _StandardDeviation)
    conn.create_aggregate("STDDEV_POP", 1, _StandardDeviation)
    conn.create_aggregate(
        "STDDEV_SAMP", 1, lambda: _StandardDeviation(sample=True)
    )
    conn.execute("PRAGMA query_only = ON")
    return conn


def execute_tenant_scoped_query(
    sql: str, company_id: str, db_path: Path = DEFAULT_DB_PATH
) -> List[Dict[str, Any]]:
    """
    Execute a validated SELECT query in a strict read-only SQLite connection.

    Defense-in-depth: we bind `company_id` as a parameter and wrap the source
    table inside a tenant-scoped CTE so rows belonging to other companies are
    physically invisible to the inner SELECT statement.
    """
    conn = get_read_only_connection(db_path)
    try:
        # Remove trailing semicolon if present before wrapping in CTE
        clean_sql = sql.strip().rstrip(";").strip()
        wrapped_sql = (
            "WITH scoped_deals AS ("
            "SELECT id, company_id, rep_name, region, product, amount_rupees, status, quarter "
            "FROM deals WHERE company_id = ?"
            ") "
            + clean_sql.replace("FROM deals", "FROM scoped_deals").replace("from deals", "FROM scoped_deals")
        )
        cursor = conn.execute(wrapped_sql, (company_id,))
        return [dict(row) for row in cursor.fetchall()]
    finally:
        conn.close()
