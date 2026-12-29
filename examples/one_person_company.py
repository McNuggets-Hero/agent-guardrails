"""A miniature multi-agent pipeline with all four guardrails switched on.

Run from the repository root:

    python examples/one_person_company.py

It simulates a planner dispatching a task to two worker agents, one of
which stalls, gets relayed, and finally reports back through the
evidence gate -- while the budget guard watches the spend.
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent_guardrails import (  # noqa: E402
    BudgetGuard,
    BudgetQuote,
    ClaimConflict,
    ClaimGuard,
    CompletionReport,
    EvidenceItem,
    RelayGuard,
    StateStore,
    render_report,
)

state = StateStore(Path(tempfile.mkdtemp()) / "state.json")
budget, claims, relay = BudgetGuard(state), ClaimGuard(state), RelayGuard(state)

TASK = "GD-001"

# 1. Quote before dispatch: estimate, cap, expected duration.
budget.quote(BudgetQuote(TASK, estimated_cost=40, cap=60,
                         estimated_minutes=30, unit="credits"))
print("quoted GD-001: estimate 40, hard cap 60 credits")

# 2. Claim the build stage. A duplicate dispatch is rejected.
claims.claim(TASK, "build", "worker-a", dispatch_id="dispatch-001")
try:
    claims.claim(TASK, "build", "worker-b", dispatch_id="dispatch-001")
except ClaimConflict as exc:
    print(f"duplicate dispatch blocked: {exc}")

# Worker A burns budget and then goes quiet.
print(budget.record_usage(TASK, 50).message)  # 83% -> warning

# 3. Fifteen minutes pass with no progress: relay to worker B.
future = time.time() + 16 * 60
for flag in relay.stuck(timeout_seconds=15 * 60, now=future):
    print(f"stuck: {flag.task_id} [{flag.stage}] owner={flag.owner} "
          f"idle={flag.idle_seconds:.0f}s")
relay.relay(TASK, "build", "worker-b",
            "worker-a stalled after the parser; tests are the remaining work",
            timeout_seconds=15 * 60, now=future)
print("relayed build stage to worker-b with handoff note")

# Worker B finishes, but the budget cap is hit on the way.
check = budget.record_usage(TASK, 10)
print(check.message)  # 60/60 -> hard stop
check = budget.approve_overrun(TASK, new_cap=80)  # human approves
print(f"human approved new cap: {check.message}")

# 4. Completion report through the evidence gate.
report = CompletionReport(
    task_id=TASK,
    tested=[EvidenceItem("unit tests pass", "tests/test_guardrails.py")],
    untested=["load behaviour under parallel dispatch"],
    claims_complete=True,
)
print()
print(render_report(report))
