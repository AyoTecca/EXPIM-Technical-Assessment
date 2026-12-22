"""Period report: SQL aggregates for revenue and expenses combined with FIFO for COGS."""

import sqlite3
from pathlib import Path

from .database import EXPENSE_TYPES, load_purchases, load_sales
from .fifo import run_fifo
from .money import margin_percent

REPORT_SQL = (Path(__file__).resolve().parent.parent / "sql" / "reporting.sql").read_text("utf-8")


def _empty_totals() -> dict:
    return dict.fromkeys(("quantity", "revenue", "cogs", *EXPENSE_TYPES), 0)


def _finish(totals: dict) -> dict:
    """Add the derived indicators to raw sums."""
    totals["expenses"] = sum(totals[kind] for kind in EXPENSE_TYPES)
    totals["total_costs"] = totals["cogs"] + totals["expenses"]
    totals["profit"] = totals["revenue"] - totals["total_costs"]
    totals["margin"] = margin_percent(totals["profit"], totals["revenue"])
    return totals


def build_report(db: sqlite3.Connection, start: str, end: str) -> dict:
    """All money values in the result are integer kopecks. Dates are inclusive."""
    # History is replayed from the beginning, so earlier operations shape FIFO state.
    fifo = run_fifo(load_purchases(db), load_sales(db), through=end)

    products = {r["id"]: r["name"] for r in db.execute("SELECT id, name FROM products ORDER BY id")}
    markets = {r["id"]: r["name"] for r in db.execute("SELECT id, name FROM marketplaces ORDER BY id")}

    by_product = {pid: _empty_totals() for pid in products}
    by_market = {mid: _empty_totals() for mid in markets}
    overall = _empty_totals()

    for row in db.execute(REPORT_SQL, {"start": start, "end": end}):
        for group in (by_product[row["product_id"]], by_market[row["marketplace_id"]], overall):
            for key in ("quantity", "revenue", *EXPENSE_TYPES):
                group[key] += row[key]

    sales = []
    rows = db.execute(
        "SELECT id, sale_date, marketplace_id, product_id, quantity, unit_price_kopecks"
        " FROM sales WHERE sale_date BETWEEN ? AND ? ORDER BY sale_date, id",
        (start, end),
    ).fetchall()
    for row in rows:
        expenses = dict(db.execute(
            "SELECT expense_type, amount_kopecks FROM sale_expenses WHERE sale_id = ?", (row["id"],)
        ).fetchall())
        cogs = fifo.cogs(row["id"])
        for group in (by_product[row["product_id"]], by_market[row["marketplace_id"]], overall):
            group["cogs"] += cogs
        line = _finish({
            "quantity": row["quantity"],
            "revenue": row["quantity"] * row["unit_price_kopecks"],
            "cogs": cogs,
            **{kind: expenses.get(kind, 0) for kind in EXPENSE_TYPES},
        })
        sales.append({
            "id": row["id"],
            "date": row["sale_date"],
            "product": products[row["product_id"]],
            "marketplace": markets[row["marketplace_id"]],
            "unit_price": row["unit_price_kopecks"],
            **line,
            "allocations": [
                {"purchase_id": a.purchase_id, "purchase_date": a.purchase_date,
                 "quantity": a.quantity, "unit_cost": a.unit_cost, "cost": a.cost}
                for a in fifo.allocations[row["id"]]
            ],
        })

    stock = {pid: {"quantity": 0, "value": 0, "batches": []} for pid in products}
    for batch in fifo.batches:
        if not batch.remaining:
            continue
        p = batch.purchase
        item = stock[p.product_id]
        item["quantity"] += batch.remaining
        item["value"] += batch.remaining * p.unit_cost
        item["batches"].append({"purchase_id": p.id, "purchase_date": p.date,
                                "quantity": batch.remaining, "unit_cost": p.unit_cost})

    purchases = [
        {"id": b.purchase.id, "date": b.purchase.date, "product": products[b.purchase.product_id],
         "quantity": b.purchase.quantity, "unit_cost": b.purchase.unit_cost,
         "total": b.purchase.quantity * b.purchase.unit_cost, "remaining": b.remaining}
        for b in fifo.batches if b.purchase.date >= start
    ]

    summary = _finish(overall)
    summary["procurement"] = sum(p["total"] for p in purchases)
    summary["inventory_quantity"] = sum(s["quantity"] for s in stock.values())
    summary["inventory_value"] = sum(s["value"] for s in stock.values())

    return {
        "period": {"start": start, "end": end},
        "summary": summary,
        "products": [
            {"id": pid, "name": name, **_finish(by_product[pid]),
             "stock_quantity": stock[pid]["quantity"], "stock_value": stock[pid]["value"],
             "stock_batches": stock[pid]["batches"]}
            for pid, name in products.items()
        ],
        "marketplaces": [
            {"id": mid, "name": name, **_finish(by_market[mid])} for mid, name in markets.items()
        ],
        "purchases": purchases,
        "sales": sales,
    }
