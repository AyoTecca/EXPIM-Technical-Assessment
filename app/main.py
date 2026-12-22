"""HTTP layer: request validation, routes and static frontend."""

import os
import re
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PlainValidator, StrictInt

from . import database, operations
from .money import MAX_EXPENSE, MAX_UNIT_PRICE, parse_rubles
from .reporting import build_report

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"
SAMPLE_START, SAMPLE_END = "2026-12-01", "2026-12-31"
MAX_QUANTITY = 100_000

FIELD_NAMES = {
    "date": "Дата", "product_id": "Товар", "marketplace_id": "Маркетплейс",
    "quantity": "Количество", "unit_price": "Цена за единицу", "commission": "Комиссия",
    "logistics": "Логистика", "advertising": "Реклама",
}


def _iso_date(value: str) -> str:
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value, re.ASCII):
        try:
            if 2000 <= date.fromisoformat(value).year <= 2100:
                return value
        except ValueError:
            pass
    raise ValueError("Некорректная дата: ожидается ГГГГ-ММ-ДД в пределах 2000–2100 годов")


def _price(value) -> int:
    kopecks = parse_rubles(value)
    if not 0 < kopecks <= MAX_UNIT_PRICE:
        raise ValueError("Цена должна быть больше нуля и не более 100 000 000 ₽")
    return kopecks


def _expense(value) -> int:
    kopecks = parse_rubles(value)
    if not 0 <= kopecks <= MAX_EXPENSE:
        raise ValueError("Расход не может быть отрицательным или больше 1 000 000 000 ₽")
    return kopecks


IsoDate = Annotated[str, AfterValidator(_iso_date)]
Price = Annotated[int, PlainValidator(_price)]
Expense = Annotated[int, PlainValidator(_expense)]
Quantity = Annotated[StrictInt, Field(gt=0, le=MAX_QUANTITY)]
RowId = Annotated[StrictInt, Field(gt=0, le=2**31)]


class PurchaseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date: IsoDate
    product_id: RowId
    quantity: Quantity
    unit_price: Price  # rubles on input, kopecks after validation


class SaleIn(PurchaseIn):
    marketplace_id: RowId
    commission: Expense
    logistics: Expense
    advertising: Expense


def _error(message: str, status: int = 422) -> JSONResponse:
    return JSONResponse({"detail": message}, status_code=status)


def create_app(db_path: Path | str | None = None) -> FastAPI:
    path = Path(db_path or os.environ.get("EXPIM_DB") or ROOT / "data" / "expim.db")

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        database.init_db(path)
        yield

    app = FastAPI(title="EXPIM — управленческая аналитика", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def on_invalid(_: Request, error: RequestValidationError):
        messages = []
        for item in error.errors():
            key = str(item["loc"][-1])
            if item["type"] == "value_error":
                text = item["msg"].removeprefix("Value error, ")
            elif item["type"] == "missing":
                text = "обязательное поле"
            elif key == "quantity":
                text = f"должно быть целым числом от 1 до {MAX_QUANTITY}"
            else:
                text = "некорректное значение"
            messages.append(f"{FIELD_NAMES.get(key, 'Запрос')}: {text}")
        return _error("; ".join(messages))

    @app.exception_handler(operations.OperationError)
    async def on_rule_violation(_: Request, error: operations.OperationError):
        return _error(str(error))

    @app.get("/api/meta")
    def meta():
        with database.transaction(path) as db:
            first, last = db.execute(
                "SELECT MIN(d), MAX(d) FROM (SELECT purchase_date AS d FROM purchase_batches"
                " UNION ALL SELECT sale_date FROM sales)"
            ).fetchone()
            return {
                "products": [dict(r) for r in db.execute("SELECT id, name FROM products ORDER BY id")],
                "marketplaces": [
                    dict(r) for r in db.execute("SELECT id, name FROM marketplaces ORDER BY id")
                ],
                "default_start": min(SAMPLE_START, first or SAMPLE_START),
                "default_end": max(SAMPLE_END, last or SAMPLE_END),
            }

    @app.get("/api/report")
    def report(start: str = SAMPLE_START, end: str = SAMPLE_END):
        try:
            _iso_date(start), _iso_date(end)
        except ValueError as error:
            return _error(str(error))
        if start > end:
            return _error("Начало периода не может быть позже его окончания")
        with database.transaction(path) as db:
            operations.ensure_report_range(db)
            return build_report(db, start, end)

    @app.post("/api/purchases", status_code=201)
    def create_purchase(body: PurchaseIn):
        new_id = operations.add_purchase(
            path, body.date, body.product_id, body.quantity, body.unit_price
        )
        return {"id": new_id}

    @app.post("/api/sales", status_code=201)
    def create_sale(body: SaleIn):
        new_id = operations.add_sale(
            path, body.date, body.marketplace_id, body.product_id, body.quantity, body.unit_price,
            {kind: getattr(body, kind) for kind in database.EXPENSE_TYPES},
        )
        return {"id": new_id}

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app()
