"""Pure FIFO logic, independent of HTTP and the database.

Operations are ordered by date; on the same date purchases come before sales,
and operations of one type are ordered by their stable id.
"""

from collections import deque
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Purchase:
    id: int
    date: str
    product_id: int
    quantity: int
    unit_cost: int  # kopecks


@dataclass(frozen=True)
class Sale:
    id: int
    date: str
    product_id: int
    quantity: int


@dataclass(frozen=True)
class Allocation:
    purchase_id: int
    purchase_date: str
    quantity: int
    unit_cost: int

    @property
    def cost(self) -> int:
        return self.quantity * self.unit_cost


@dataclass
class Batch:
    purchase: Purchase
    remaining: int


@dataclass
class FifoResult:
    allocations: dict[int, list[Allocation]] = field(default_factory=dict)  # by sale id
    batches: list[Batch] = field(default_factory=list)  # every batch with its remainder

    def cogs(self, sale_id: int) -> int:
        return sum(a.cost for a in self.allocations[sale_id])


class InsufficientStock(Exception):
    def __init__(self, sale: Sale, available: int):
        super().__init__(f"sale {sale.id}: requested {sale.quantity}, available {available}")
        self.sale = sale
        self.available = available


def run_fifo(purchases: list[Purchase], sales: list[Sale], through: str | None = None) -> FifoResult:
    """Replay history up to and including `through` (ISO date)."""
    events = [(p.date, 0, p.id, p) for p in purchases] + [(s.date, 1, s.id, s) for s in sales]
    events.sort(key=lambda e: e[:3])

    result = FifoResult()
    queues: dict[int, deque[Batch]] = {}
    for date, _, _, operation in events:
        if through is not None and date > through:
            break
        queue = queues.setdefault(operation.product_id, deque())
        if isinstance(operation, Purchase):
            batch = Batch(operation, operation.quantity)
            queue.append(batch)
            result.batches.append(batch)
            continue

        available = sum(b.remaining for b in queue)
        if operation.quantity > available:
            raise InsufficientStock(operation, available)
        needed = operation.quantity
        taken = result.allocations[operation.id] = []
        while needed:
            batch = queue[0]
            quantity = min(needed, batch.remaining)
            p = batch.purchase
            taken.append(Allocation(p.id, p.date, quantity, p.unit_cost))
            batch.remaining -= quantity
            needed -= quantity
            if not batch.remaining:
                queue.popleft()
    return result
