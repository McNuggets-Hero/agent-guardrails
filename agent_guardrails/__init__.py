"""Agent Pipeline Guardrails.

Four small, dependency-free guardrails for multi-agent pipelines:
budget hard-stop, claim lock, evidence gate, and timeout relay.
"""

from .budget import BudgetCheck, BudgetGuard, BudgetQuote, BudgetStatus
from .claim import ClaimConflict, ClaimGuard
from .evidence import (
    CompletionReport,
    EvidenceItem,
    EvidenceVerdict,
    render_report,
    validate_report,
)
from .relay import RelayFlag, RelayGuard
from .state import StateStore

__version__ = "0.1.0"

__all__ = [
    "BudgetCheck",
    "BudgetGuard",
    "BudgetQuote",
    "BudgetStatus",
    "ClaimConflict",
    "ClaimGuard",
    "CompletionReport",
    "EvidenceItem",
    "EvidenceVerdict",
    "RelayFlag",
    "RelayGuard",
    "StateStore",
    "render_report",
    "validate_report",
]
