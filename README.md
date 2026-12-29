# Agent Pipeline Guardrails

Four small, dependency-free guardrails for multi-agent pipelines:
**budget hard-stop, claim lock, evidence gate, and timeout relay.**

Born from running a real multi-agent pipeline -- one human dispatching
work to several AI agents across dozens of task tickets. The failures
were never exotic. They were the same four, over and over:

1. A task quietly burned far more quota than anyone agreed to.
2. Two agents picked up the same task and paid for it twice.
3. An agent reported "done" for work nobody had actually tested.
4. An agent went silent mid-task while holding the work hostage.

This library turns the rules that fixed those failures into code you can
drop into any orchestrator. Python standard library only; state lives in
one JSON file you can inspect and diff.

## The four guardrails

### 1. Budget hard-stop

Every task is quoted **before dispatch**: estimated cost, expected
duration, and a hard cap. Usage is checked against the cap while the
task runs:

- below 80% of cap: keep going
- 80-100%: warning, surfaced to a human
- at 100%: **hard stop** -- the task pauses until a human explicitly
  approves a higher cap. Approval raises the cap; it never resets usage.

### 2. Claim lock

One owner per task per stage. Every dispatch carries a unique
`dispatch_id`, so a retried dispatch of work that is already running is
rejected instead of duplicated. Ownership changes only through a
handoff that requires a written note -- the lock is never silently
stolen, and the next owner inherits context instead of redoing discovery.

### 3. Evidence gate

Completion reports have two columns: **tested** and **not yet verified**.
Every tested claim must point at its evidence (a test, a log, an
artifact). A report that claims completion with an empty tested column,
or with tested claims that have no evidence location, is rejected.
Untested work can be reported as progress, never as done.

### 4. Timeout relay

Agents that stop making progress rarely say so. Claims carry a
last-progress timestamp (updated via heartbeat); anything idle past the
timeout (15 minutes by default) is flagged for relay, with the previous
owner, dispatch id, and latest handoff note attached. Relay refuses to
touch tasks that are still making progress.

## Quick start

No installation needed beyond Python 3.10+. Clone and run:

```bash
python -m agent_guardrails --help
python examples/one_person_company.py
python -m unittest discover -s tests -v
```

Or install it as a package:

```bash
pip install .
agent-guardrails --help
```

## Library usage

```python
from agent_guardrails import (
    BudgetGuard, BudgetQuote, ClaimGuard, CompletionReport,
    EvidenceItem, RelayGuard, StateStore, validate_report,
)

store = StateStore("pipeline-state.json")
budget, claims, relay = BudgetGuard(store), ClaimGuard(store), RelayGuard(store)

# Quote before dispatch
budget.quote(BudgetQuote("TASK-1", estimated_cost=40, cap=60,
                         estimated_minutes=30, unit="credits"))

# Claim the stage; a second claim raises ClaimConflict
claims.claim("TASK-1", "build", "worker-a", dispatch_id="d-001")
claims.heartbeat("TASK-1", "build", "worker-a")

# Track spend; at 100% of cap this returns HARD_STOP
check = budget.record_usage("TASK-1", 50)
print(check.status, check.message)

# Flag anything idle for over 15 minutes
for flag in relay.stuck():
    print("stuck:", flag.task_id, flag.owner, flag.idle_seconds)

# Report through the evidence gate
verdict = validate_report(CompletionReport(
    task_id="TASK-1",
    tested=[EvidenceItem("unit tests pass", "tests/test_guardrails.py")],
    untested=["behaviour under parallel dispatch"],
    claims_complete=True,
))
assert verdict.accepted
```

## CLI usage

Exit code `0` means the guardrail passed, `1` means it blocked the
action, so shell scripts and orchestrators can branch without parsing
output. Add `--json` for machine-readable detail, `--state PATH` to
choose the state file.

```bash
python -m agent_guardrails budget-quote TASK-1 --estimate 40 --cap 60 --minutes 30
python -m agent_guardrails claim TASK-1 build worker-a --dispatch-id d-001
python -m agent_guardrails budget-use TASK-1 50        # warning at 80%
python -m agent_guardrails budget-use TASK-1 10        # hard stop, exit 1
python -m agent_guardrails budget-approve TASK-1 --new-cap 80
python -m agent_guardrails relay-check                 # list stuck claims
python -m agent_guardrails handoff TASK-1 build worker-a worker-b \
    --note "parser done, tests remaining"
python -m agent_guardrails evidence-check TASK-1 --claims-complete \
    --tested "unit tests pass::tests/test_guardrails.py" \
    --untested "parallel dispatch behaviour"
python -m agent_guardrails status
```

## Where this came from

The rules were abstracted from operating a one-person company made of AI
agents: a dispatcher agent breaking goals into tickets, a planner agent
writing specs, worker agents executing in parallel, and a human who only
approves spending, publishing, and deletion. Dozens of tickets in, the
expensive failures were coordination failures, not model failures --
duplicate dispatch, silent stalls, optimistic "done" reports, and quota
spent before anyone noticed. Each guardrail here is the smallest rule
that would have prevented one of those, written down as code instead of
as a prompt instruction an agent can forget.

## Design notes

- **Zero dependencies.** Standard library only, so it can be vendored
  into any project.
- **JSON state, atomic writes.** One file, human-readable, crash-safe.
- **Guardrails advise and block; humans decide.** The budget guard can
  pause a task, but only a human approval raises the cap. The relay
  guard flags stuck work, but handoff still requires a note.
- **Not a scheduler.** This library does not run agents or assign work;
  it sits inside whatever orchestrator you already have.

## License

MIT. See [LICENSE](LICENSE).
