"""Budget guardrail: quote before dispatch, warn at 80%, hard-stop at 100%.

Every task is quoted before it is dispatched: estimated cost (tokens,
credits, dollars, minutes -- the unit is yours), expected duration, and a
hard cap. While the task runs, usage is checked against the cap:

- below 80% of cap  -> OK, keep going
- 80% to 100%       -> WARN, surface it to a human
- at or above 100%  -> HARD_STOP, pause until a human explicitly approves
  continuing (approval raises the cap; it never silently resets usage)
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from enum import Enum

from .state import StateStore

WARN_RATIO = 0.80


class BudgetStatus(str, Enum):
    OK = "ok"
    WARN = "warn"
    HARD_STOP = "hard_stop"


@dataclass
class BudgetQuote:
    task_id: str
    estimated_cost: float
    cap: float
    estimated_minutes: float | None = None
    unit: str = "credits"

    def validate(self) -> None:
        if self.cap <= 0:
            raise ValueError("cap must be positive")
        if self.estimated_cost < 0:
            raise ValueError("estimated_cost must not be negative")
        if self.estimated_cost > self.cap:
            raise ValueError(
                "estimated_cost exceeds cap; raise the cap or shrink the task "
                "before dispatch instead of planning to overrun"
            )


@dataclass
class BudgetCheck:
    task_id: str
    status: BudgetStatus
    used: float
    cap: float
    ratio: float
    message: str

    @property
    def may_continue(self) -> bool:
        return self.status is not BudgetStatus.HARD_STOP


class BudgetGuard:
    def __init__(self, store: StateStore) -> None:
        self._store = store

    def quote(self, quote: BudgetQuote) -> dict:
        """Record a pre-dispatch quote. Required before usage is tracked."""
        quote.validate()
        record = asdict(quote)
        record.update(
            used=0.0,
            approved_overruns=0,
            quoted_at=time.time(),
        )
        self._store.data["budgets"][quote.task_id] = record
        self._store.save()
        return record

    def _record(self, task_id: str) -> dict:
        try:
            return self._store.data["budgets"][task_id]
        except KeyError:
            raise KeyError(
                f"no budget quote for task {task_id!r}; quote before dispatch"
            ) from None

    def record_usage(self, task_id: str, amount: float) -> BudgetCheck:
        if amount < 0:
            raise ValueError("usage amount must not be negative")
        record = self._record(task_id)
        record["used"] += amount
        self._store.save()
        return self.check(task_id)

    def check(self, task_id: str) -> BudgetCheck:
        record = self._record(task_id)
        used, cap = record["used"], record["cap"]
        ratio = used / cap if cap else 1.0
        unit = record.get("unit", "credits")
        if ratio >= 1.0:
            status = BudgetStatus.HARD_STOP
            message = (
                f"budget exhausted: {used:g}/{cap:g} {unit} "
                f"({ratio:.0%}). Paused; a human must approve a higher cap "
                "before this task continues."
            )
        elif ratio >= WARN_RATIO:
            status = BudgetStatus.WARN
            message = (
                f"budget warning: {used:g}/{cap:g} {unit} ({ratio:.0%}). "
                "Surface this to a human before it hits the cap."
            )
        else:
            status = BudgetStatus.OK
            message = f"within budget: {used:g}/{cap:g} {unit} ({ratio:.0%})."
        return BudgetCheck(task_id, status, used, cap, ratio, message)

    def approve_overrun(self, task_id: str, new_cap: float) -> BudgetCheck:
        """Human approval to continue past the cap. Raises cap, keeps usage."""
        record = self._record(task_id)
        if new_cap <= record["cap"]:
            raise ValueError("new_cap must be higher than the current cap")
        record["cap"] = new_cap
        record["approved_overruns"] += 1
        self._store.save()
        return self.check(task_id)
