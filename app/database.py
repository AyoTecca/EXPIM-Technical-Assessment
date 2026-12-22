"""SQLite access: connections, transactions, schema and the sample dataset."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .fifo import Purchase, Sale

EXPENSE_TYPES = ("commission", "logistics", "advertising")

SCHEMA = """
CREATE TABLE IF NOT EXISTS app_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS marketplaces (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS marketplace_products (
    marketplace_id INTEGER NOT NULL REFERENCES marketplaces(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    external_sku TEXT NOT NULL,
    PRIMARY KEY (marketplace_id, product_id),
    UNIQUE (marketplace_id, external_sku)
);
CREATE TABLE IF NOT EXISTS purchase_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    purchase_date TEXT NOT NULL,
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_cost_kopecks INTEGER NOT NULL CHECK (unit_cost_kopecks > 0)
);
CREATE TABLE IF NOT EXISTS sales (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_date TEXT NOT NULL,
    marketplace_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_price_kopecks INTEGER NOT NULL CHECK (unit_price_kopecks > 0),
    FOREIGN KEY (marketplace_id, product_id)
        REFERENCES marketplace_products(marketplace_id, product_id)
);
CREATE TABLE IF NOT EXISTS sale_expenses (
    sale_id INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    expense_type TEXT NOT NULL CHECK (expense_type IN ('commission', 'logistics', 'advertising')),
    amount_kopecks INTEGER NOT NULL CHECK (amount_kopecks >= 0),
    PRIMARY KEY (sale_id, expense_type)
);
CREATE INDEX IF NOT EXISTS idx_sales_date ON sales(sale_date);
"""


def connect(path: Path) -> sqlite3.Connection:
    # isolation_level=None: transactions are opened and closed explicitly below.
    connection = sqlite3.connect(path, timeout=10, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


@contextmanager
def transaction(path: Path, write: bool = False):
    """One connection, one transaction. `write` takes the write lock up front."""
    connection = connect(path)
    try:
        connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield connection
        except BaseException:
            connection.rollback()
            raise
        connection.commit()
    finally:
        connection.close()


def load_purchases(connection: sqlite3.Connection) -> list[Purchase]:
    rows = connection.execute(
        "SELECT id, purchase_date, product_id, quantity, unit_cost_kopecks FROM purchase_batches"
    )
    return [Purchase(*row) for row in rows]


def load_sales(connection: sqlite3.Connection) -> list[Sale]:
    rows = connection.execute("SELECT id, sale_date, product_id, quantity FROM sales")
    return [Sale(*row) for row in rows]


def insert_purchase(connection, date: str, product_id: int, quantity: int, unit_cost: int) -> int:
    cursor = connection.execute(
        "INSERT INTO purchase_batches (purchase_date, product_id, quantity, unit_cost_kopecks)"
        " VALUES (?, ?, ?, ?)",
        (date, product_id, quantity, unit_cost),
    )
    return cursor.lastrowid


def insert_sale(connection, date: str, marketplace_id: int, product_id: int, quantity: int,
                unit_price: int, expenses: dict[str, int]) -> int:
    sale_id = connection.execute(
        "INSERT INTO sales (sale_date, marketplace_id, product_id, quantity, unit_price_kopecks)"
        " VALUES (?, ?, ?, ?, ?)",
        (date, marketplace_id, product_id, quantity, unit_price),
    ).lastrowid
    connection.executemany(
        "INSERT INTO sale_expenses (sale_id, expense_type, amount_kopecks) VALUES (?, ?, ?)",
        [(sale_id, kind, expenses[kind]) for kind in EXPENSE_TYPES],
    )
    return sale_id


def init_db(path: Path) -> None:
    """Create the schema and load the sample dataset exactly once."""
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = connect(path)
    try:
        connection.executescript(SCHEMA)
    finally:
        connection.close()
    with transaction(path, write=True) as db:
        if not db.execute("SELECT 1 FROM app_meta WHERE key = 'seeded'").fetchone():
            _seed(db)
            db.execute("INSERT INTO app_meta (key, value) VALUES ('seeded', '1')")


def _seed(db: sqlite3.Connection) -> None:
    db.executemany("INSERT INTO products (id, name) VALUES (?, ?)", [(1, "Товар А"), (2, "Товар Б")])
    db.executemany(
        "INSERT INTO marketplaces (id, code, name) VALUES (?, ?, ?)",
        [(1, "ozon", "Ozon"), (2, "wb", "Wildberries")],
    )
    db.executemany(
        "INSERT INTO marketplace_products (marketplace_id, product_id, external_sku) VALUES (?, ?, ?)",
        [(1, 1, "OZON-A"), (1, 2, "OZON-B"), (2, 1, "WB-A"), (2, 2, "WB-B")],
    )
    for date, product, quantity, rubles in [
        ("2026-12-01", 1, 1, 800),
        ("2026-12-03", 1, 3, 1000),
        ("2026-12-04", 2, 5, 600),
    ]:
        insert_purchase(db, date, product, quantity, rubles * 100)
    for date, marketplace, product, quantity, rubles, expenses in [
        ("2026-12-05", 1, 1, 2, 1500, (300, 100, 150)),
        ("2026-12-06", 2, 1, 1, 1500, (150, 50, 100)),
        ("2026-12-07", 1, 2, 2, 1200, (240, 120, 80)),
    ]:
        insert_sale(db, date, marketplace, product, quantity, rubles * 100,
                    {kind: value * 100 for kind, value in zip(EXPENSE_TYPES, expenses)})
