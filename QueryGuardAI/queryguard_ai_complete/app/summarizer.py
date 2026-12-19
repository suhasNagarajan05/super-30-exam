"""Plain-English summary generator with Indian numbering format."""

from typing import Any, Dict, List


def format_inr(amount: int) -> str:
    """Format an integer amount in Indian Rupee grouping (e.g., 450000 -> Rs 4,50,000)."""
    s = str(abs(int(amount)))
    if len(s) <= 3:
        formatted = s
    else:
        last_three = s[-3:]
        rest = s[:-3]
        groups = []
        while len(rest) > 2:
            groups.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.insert(0, rest)
        formatted = ",".join(groups) + "," + last_three
    prefix = "-Rs " if amount < 0 else "Rs "
    return f"{prefix}{formatted}"


def build_summary(rows: List[Dict[str, Any]]) -> str:
    """Generate a concise plain-English summary from query result rows."""
    if not rows:
        return "No matching records found for your company."

    first = rows[0]
    if "total" in first:
        ranked_rows = sorted(rows, key=lambda row: row["total"], reverse=True)
        first = ranked_rows[0]

        if "rep" in first:
            lead_rep = first["rep"]
            lead_total = format_inr(first["total"])
            if len(ranked_rows) == 1:
                return f"{lead_rep} leads with {lead_total}."
            others = ", ".join(
                f"{row['rep']} ({format_inr(row['total'])})" for row in ranked_rows[1:]
            )
            return f"{lead_rep} leads with {lead_total}, followed by {others}."

        if "region" in first:
            return f"Top region is {first['region']} with {format_inr(first['total'])}."

        if "product" in first:
            return f"Top product is {first['product']} with {format_inr(first['total'])}."

    return f"Found {len(rows)} matching record(s) for your company."
