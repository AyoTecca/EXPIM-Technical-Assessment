"""Business rules are verified through the real API on a temporary database."""

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.money import parse_rubles


def rub(value):
    return value * 100


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "test.db"


@pytest.fixture
def client(db_path):
    with TestClient(create_app(db_path)) as test_client:
        yield test_client


def report(client, start="2026-12-01", end="2026-12-31"):
    response = client.get("/api/report", params={"start": start, "end": end})
    assert response.status_code == 200, response.text
    return response.json()


def assert_amounts(actual, **expected):
    for key, value in expected.items():
        assert actual[key] == rub(value), key


def purchase(**changes):
    return {"date": "2026-12-10", "product_id": 1, "quantity": 2, "unit_price": "1100", **changes}


def sale(**changes):
    return {"date": "2026-12-11", "marketplace_id": 2, "product_id": 1, "quantity": 1,
            "unit_price": "2000", "commission": "0", "logistics": "0", "advertising": "0", **changes}


def test_sample_dataset_totals(client):
    data = report(client)
    summary = data["summary"]
    assert_amounts(summary, procurement=6800, revenue=6900, cogs=4000, commission=690,
                   logistics=270, advertising=330, expenses=1290, total_costs=5290,
                   profit=1610, inventory_value=2800)
    assert summary["margin"] == "23.33"
    assert summary["inventory_quantity"] == 4
    assert summary["procurement"] == summary["cogs"] + summary["inventory_value"]

    expected_sales = [(3000, 1800, 550, 650), (1500, 1000, 300, 200), (2400, 1200, 440, 760)]
    for line, (revenue, cogs, expenses, profit) in zip(data["sales"], expected_sales, strict=True):
        assert_amounts(line, revenue=revenue, cogs=cogs, expenses=expenses, profit=profit)

    a, b = data["products"]
    assert_amounts(a, revenue=4500, cogs=2800, expenses=850, profit=850, stock_value=1000)
    assert_amounts(b, revenue=2400, cogs=1200, expenses=440, profit=760, stock_value=1800)
    assert (a["stock_quantity"], b["stock_quantity"]) == (1, 3)

    ozon, wb = data["marketplaces"]
    assert_amounts(ozon, revenue=5400, cogs=3000, expenses=990, profit=1410)
    assert_amounts(wb, revenue=1500, cogs=1000, expenses=300, profit=200)


def test_fifo_consumes_several_batches(client):
    first = report(client)["sales"][0]
    assert [(a["quantity"], a["unit_cost"]) for a in first["allocations"]] == [
        (1, rub(800)), (1, rub(1000))]


def test_period_filter_keeps_earlier_fifo_history(client):
    data = report(client, "2026-12-06", "2026-12-07")
    assert_amounts(data["summary"], revenue=3900, cogs=2200, expenses=740, profit=960,
                   inventory_value=2800)
    assert data["summary"]["inventory_quantity"] == 4


def test_insufficient_inventory_is_rejected_and_rolled_back(client, db_path):
    response = client.post("/api/sales", json=sale(quantity=2))
    assert response.status_code == 422
    assert "Недостаточно товара" in response.json()["detail"]
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 3
        assert db.execute("SELECT COUNT(*) FROM sale_expenses").fetchone()[0] == 9


def test_backdated_sale_that_breaks_a_later_sale_is_rejected(client):
    # On 03.12 four units exist, but the later sales need three of them.
    response = client.post("/api/sales", json=sale(date="2026-12-04", quantity=2))
    assert response.status_code == 422
    assert "задним числом" in response.json()["detail"]
    assert len(report(client)["sales"]) == 3


def test_sale_cannot_consume_a_future_purchase(client):
    assert client.post("/api/purchases", json=purchase(date="2026-12-20")).status_code == 201
    assert client.post("/api/sales", json=sale(date="2026-12-19", quantity=2)).status_code == 422


def test_new_operations_recalculate_report(client):
    assert client.post("/api/purchases", json=purchase()).status_code == 201
    response = client.post("/api/sales", json=sale(quantity=2, commission="0,50"))
    assert response.status_code == 201
    summary = report(client)["summary"]
    assert summary["revenue"] == rub(10900)
    assert summary["cogs"] == rub(4000 + 1000 + 1100)
    assert summary["expenses"] == rub(1290) + 50
    assert summary["inventory_value"] == rub(2800 + 2200 - 2100)


SAFE_KOPECKS = 9_007_199_254_740_991
SEED_LEDGER_KOPECKS = rub(6800 + 6900 + 1290)
MAX_PRICE_KOPECKS = rub(100_000_000)
MAX_OPERATION_KOPECKS = 100_000 * MAX_PRICE_KOPECKS


def post_procurement(client, kopecks):
    full_lots, remainder = divmod(kopecks, MAX_OPERATION_KOPECKS)
    units, last_unit = divmod(remainder, MAX_PRICE_KOPECKS)
    lots = [(100_000, "100000000")] * full_lots
    if units:
        lots.append((units, "100000000"))
    if last_unit:
        whole, cents = divmod(last_unit, 100)
        lots.append((1, f"{whole}.{cents:02d}"))
    for quantity, unit_price in lots:
        response = client.post("/api/purchases", json=purchase(quantity=quantity, unit_price=unit_price))
        assert response.status_code == 201, response.text


def test_procurement_can_reach_safe_limit_but_cannot_exceed_it(client, db_path):
    added = SAFE_KOPECKS - SEED_LEDGER_KOPECKS
    post_procurement(client, added)
    at_limit = report(client)
    assert at_limit["summary"]["procurement"] == rub(6800) + added
    assert at_limit["summary"]["inventory_value"] == rub(2800) + added
    historical = report(client, "2026-12-10", "2026-12-10")["summary"]
    assert historical["procurement"] == added and historical["inventory_value"] == rub(2800) + added

    rejected = client.post("/api/purchases", json=purchase(quantity=1, unit_price="0.01"))
    assert rejected.status_code == 422
    assert "лимит отчётности" in rejected.json()["detail"]
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM purchase_batches").fetchone()[0] == len(at_limit["purchases"])
    assert report(client) == at_limit


def test_sale_checks_combined_limit_and_rolls_back_expenses(client, db_path):
    added = SAFE_KOPECKS - SEED_LEDGER_KOPECKS - MAX_OPERATION_KOPECKS - 1
    post_procurement(client, added)
    before = report(client)
    sale_body = sale(quantity=100_000, unit_price="100000000", commission="0.02")
    rejected = client.post("/api/sales", json=sale_body)
    assert rejected.status_code == 422
    assert "лимит отчётности" in rejected.json()["detail"]
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 3
        assert db.execute("SELECT COUNT(*) FROM sale_expenses").fetchone()[0] == 9
    assert report(client) == before

    sale_body["commission"] = "0.01"
    accepted = client.post("/api/sales", json=sale_body)
    assert accepted.status_code == 201, accepted.text
    result = report(client)
    summary = result["summary"]
    sale_cogs = rub(1000) + 99_999 * MAX_PRICE_KOPECKS
    cogs = rub(4000) + sale_cogs
    expenses = rub(1290) + 1
    assert summary["procurement"] + summary["revenue"] + summary["expenses"] == SAFE_KOPECKS
    assert summary["cogs"] == cogs
    assert summary["total_costs"] == cogs + expenses
    assert summary["profit"] == rub(6900) + MAX_OPERATION_KOPECKS - cogs - expenses
    assert summary["inventory_value"] == rub(6800) + added - cogs
    last = result["sales"][-1]
    assert last["cogs"] == sum(line["cost"] for line in last["allocations"]) == sale_cogs
    for grouping in ("products", "marketplaces"):
        for field in ("revenue", "cogs", "expenses", "total_costs", "profit"):
            assert sum(row[field] for row in result[grouping]) == summary[field]


# 9 224 maximum-size rows exceed the range of a SQLite integer SUM.
@pytest.mark.parametrize("lots", [10, 9_224])
def test_over_limit_legacy_database_returns_a_validation_error(client, db_path, lots):
    with sqlite3.connect(db_path) as db:
        db.executemany(
            "INSERT INTO purchase_batches (purchase_date, product_id, quantity, unit_cost_kopecks)"
            " VALUES (?, ?, ?, ?)",
            [("2026-12-10", 1, 100_000, MAX_PRICE_KOPECKS)] * lots,
        )
    response = client.get("/api/report")
    assert response.status_code == 422
    assert "лимит отчётности" in response.json()["detail"]


def test_same_day_purchase_is_processed_before_sale(client):
    assert client.post("/api/sales", json=sale(date="2026-12-10", quantity=3)).status_code == 422
    assert client.post("/api/purchases", json=purchase()).status_code == 201
    assert client.post("/api/sales", json=sale(date="2026-12-10", quantity=3)).status_code == 201


def test_period_without_sales_has_no_margin(client):
    summary = report(client, "2026-12-01", "2026-12-04")["summary"]
    assert summary["revenue"] == 0
    assert summary["margin"] is None
    assert summary["inventory_value"] == summary["procurement"] == rub(6800)


def test_money_is_parsed_exactly():
    assert parse_rubles("0.29") == 29
    assert parse_rubles("1 000,10") == 100010
    assert parse_rubles("5.500") == 550
    for bad in ("1.001", "abc", "1e3", "NaN", "", 0.29, True):
        with pytest.raises(ValueError):
            parse_rubles(bad)


@pytest.mark.parametrize("url, body", [
    ("/api/purchases", purchase(quantity=0)),
    ("/api/purchases", purchase(quantity=1.5)),
    ("/api/purchases", purchase(unit_price="0")),
    ("/api/purchases", purchase(unit_price="10.005")),
    ("/api/purchases", purchase(unit_price=10.5)),
    ("/api/purchases", purchase(date="2026-02-30")),
    ("/api/purchases", purchase(product_id=99)),
    ("/api/sales", sale(marketplace_id=99)),
    ("/api/sales", sale(logistics="-1")),
    ("/api/sales", {k: v for k, v in sale().items() if k != "advertising"}),
])
def test_api_rejects_invalid_input(client, url, body):
    response = client.post(url, json=body)
    assert response.status_code == 422, response.text
    assert any("а" <= ch <= "я" for ch in response.json()["detail"].lower())


def test_invalid_period_is_rejected(client):
    assert client.get("/api/report?start=2026-12-07&end=2026-12-06").status_code == 422
    assert client.get("/api/report?start=20261201").status_code == 422


def test_data_persists_and_seed_is_idempotent(db_path):
    with TestClient(create_app(db_path)) as first:
        assert first.post("/api/purchases", json=purchase()).status_code == 201
    with TestClient(create_app(db_path)) as second:
        assert len(report(second)["purchases"]) == 4
        assert len(report(second)["sales"]) == 3


def test_frontend_is_served(client):
    assert "EXPIM" in client.get("/").text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/styles.css").status_code == 200
