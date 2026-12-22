"""Write use cases: validation and insertion share one write transaction."""

from pathlib import Path

from . import database
from .fifo import InsufficientStock, run_fifo


class OperationError(Exception):
    """A business rule was violated; the message is shown to the user."""


def _require(db, table: str, row_id: int, message: str) -> None:
    # `table` is always one of the constants used below, never user input.
    if not db.execute(f"SELECT 1 FROM {table} WHERE id = ?", (row_id,)).fetchone():
        raise OperationError(message)


def add_purchase(path: Path, date: str, product_id: int, quantity: int, unit_cost: int) -> int:
    with database.transaction(path, write=True) as db:
        _require(db, "products", product_id, "Товар не найден")
        # A purchase only adds stock, so it can never invalidate the timeline.
        return database.insert_purchase(db, date, product_id, quantity, unit_cost)


def add_sale(path: Path, date: str, marketplace_id: int, product_id: int, quantity: int,
             unit_price: int, expenses: dict[str, int]) -> int:
    with database.transaction(path, write=True) as db:
        _require(db, "products", product_id, "Товар не найден")
        _require(db, "marketplaces", marketplace_id, "Маркетплейс не найден")
        sale_id = database.insert_sale(
            db, date, marketplace_id, product_id, quantity, unit_price, expenses
        )
        try:
            # Replay the whole timeline including the new row; raising rolls it back.
            run_fifo(database.load_purchases(db), database.load_sales(db))
        except InsufficientStock as error:
            failed = error.sale
            shown = ".".join(reversed(failed.date.split("-")))
            if failed.id == sale_id:
                raise OperationError(
                    f"Недостаточно товара на {shown}: доступно {error.available} шт.,"
                    f" требуется {failed.quantity} шт."
                ) from error
            raise OperationError(
                f"Продажа задним числом отклонена: после неё не хватит товара для продажи от {shown}"
                f" (доступно {error.available} шт., требуется {failed.quantity} шт.)"
            ) from error
        return sale_id
