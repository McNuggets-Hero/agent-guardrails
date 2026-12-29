"""Command-line interface: python -m agent_guardrails <command> ...

Exit codes: 0 = guardrail passed, 1 = guardrail blocked the action,
2 = usage error. Scripts and orchestrators can branch on the exit code
without parsing output; --json gives machine-readable detail.
"""

from __future__ import annotations

import argparse
import json
import sys

from .budget import BudgetGuard, BudgetQuote, BudgetStatus
from .claim import ClaimConflict, ClaimGuard
from .evidence import CompletionReport, EvidenceItem, validate_report
from .relay import DEFAULT_TIMEOUT_SECONDS, RelayGuard
from .state import DEFAULT_STATE_PATH, StateStore


def _emit(payload: dict, as_json: bool, human: str) -> None:
    print(json.dumps(payload, indent=2) if as_json else human)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agent-guardrails",
        description="Budget, claim, evidence, and relay guardrails "
        "for multi-agent pipelines.",
    )
    parser.add_argument("--state", default=DEFAULT_STATE_PATH,
                        help="path to the JSON state file")
    parser.add_argument("--json", action="store_true",
                        help="machine-readable output")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("budget-quote", help="quote a task before dispatch")
    p.add_argument("task_id")
    p.add_argument("--estimate", type=float, required=True)
    p.add_argument("--cap", type=float, required=True)
    p.add_argument("--minutes", type=float)
    p.add_argument("--unit", default="credits")

    p = sub.add_parser("budget-use", help="record usage against a quote")
    p.add_argument("task_id")
    p.add_argument("amount", type=float)

    p = sub.add_parser("budget-check", help="check budget status")
    p.add_argument("task_id")

    p = sub.add_parser("budget-approve",
                       help="human approval: raise the cap")
    p.add_argument("task_id")
    p.add_argument("--new-cap", type=float, required=True)

    p = sub.add_parser("claim", help="claim a task stage for an owner")
    p.add_argument("task_id")
    p.add_argument("stage")
    p.add_argument("owner")
    p.add_argument("--dispatch-id")

    p = sub.add_parser("heartbeat", help="record progress on a claim")
    p.add_argument("task_id")
    p.add_argument("stage")
    p.add_argument("owner")

    p = sub.add_parser("release", help="release a claim")
    p.add_argument("task_id")
    p.add_argument("stage")
    p.add_argument("owner")
    p.add_argument("--note")

    p = sub.add_parser("handoff", help="relay a claim to a new owner")
    p.add_argument("task_id")
    p.add_argument("stage")
    p.add_argument("from_owner")
    p.add_argument("to_owner")
    p.add_argument("--note", required=True)

    p = sub.add_parser("evidence-check",
                       help="validate a completion report")
    p.add_argument("task_id")
    p.add_argument("--tested", action="append", default=[],
                   metavar="CLAIM::LOCATION",
                   help="repeatable; claim and evidence location")
    p.add_argument("--untested", action="append", default=[])
    p.add_argument("--claims-complete", action="store_true")

    p = sub.add_parser("relay-check", help="list stuck claims")
    p.add_argument("--timeout", type=float,
                   default=DEFAULT_TIMEOUT_SECONDS)

    sub.add_parser("status", help="show claims, budgets, handoffs")

    args = parser.parse_args(argv)
    store = StateStore(args.state)
    budget, claims, relay = BudgetGuard(store), ClaimGuard(store), RelayGuard(store)

    try:
        if args.command == "budget-quote":
            record = budget.quote(BudgetQuote(
                args.task_id, args.estimate, args.cap,
                estimated_minutes=args.minutes, unit=args.unit))
            _emit(record, args.json,
                  f"quoted {args.task_id}: estimate {args.estimate:g}, "
                  f"cap {args.cap:g} {args.unit}")
            return 0

        if args.command in ("budget-use", "budget-check", "budget-approve"):
            if args.command == "budget-use":
                check = budget.record_usage(args.task_id, args.amount)
            elif args.command == "budget-approve":
                check = budget.approve_overrun(args.task_id, args.new_cap)
            else:
                check = budget.check(args.task_id)
            _emit({"task_id": check.task_id, "status": check.status.value,
                   "used": check.used, "cap": check.cap,
                   "ratio": round(check.ratio, 4),
                   "message": check.message},
                  args.json, check.message)
            return 1 if check.status is BudgetStatus.HARD_STOP else 0

        if args.command == "claim":
            record = claims.claim(args.task_id, args.stage, args.owner,
                                  dispatch_id=args.dispatch_id)
            _emit(record, args.json,
                  f"claimed {args.task_id} [{args.stage}] for {args.owner} "
                  f"(dispatch {record['dispatch_id']})")
            return 0

        if args.command == "heartbeat":
            claims.heartbeat(args.task_id, args.stage, args.owner)
            _emit({"ok": True}, args.json, "progress recorded")
            return 0

        if args.command == "release":
            claims.release(args.task_id, args.stage, args.owner,
                           handoff_note=args.note)
            _emit({"ok": True}, args.json,
                  f"released {args.task_id} [{args.stage}]")
            return 0

        if args.command == "handoff":
            record = claims.handoff(args.task_id, args.stage,
                                    args.from_owner, args.to_owner,
                                    args.note)
            _emit(record, args.json,
                  f"handed {args.task_id} [{args.stage}] to {args.to_owner} "
                  f"(dispatch {record['dispatch_id']})")
            return 0

        if args.command == "evidence-check":
            tested = []
            for raw in args.tested:
                claim, _, location = raw.partition("::")
                tested.append(EvidenceItem(claim.strip(), location.strip()))
            verdict = validate_report(CompletionReport(
                task_id=args.task_id, tested=tested,
                untested=args.untested,
                claims_complete=args.claims_complete))
            human = ("evidence gate: PASS" if verdict.accepted else
                     "evidence gate: REJECTED\n" +
                     "\n".join(f"- {p}" for p in verdict.problems))
            _emit({"task_id": verdict.task_id,
                   "accepted": verdict.accepted,
                   "problems": verdict.problems}, args.json, human)
            return 0 if verdict.accepted else 1

        if args.command == "relay-check":
            flags = relay.stuck(timeout_seconds=args.timeout)
            payload = [{"task_id": f.task_id, "stage": f.stage,
                        "owner": f.owner, "dispatch_id": f.dispatch_id,
                        "idle_seconds": round(f.idle_seconds),
                        "last_handoff_note": f.last_handoff_note}
                       for f in flags]
            human = ("\n".join(
                f"STUCK {f.task_id} [{f.stage}] owner={f.owner} "
                f"idle={f.idle_seconds:.0f}s dispatch={f.dispatch_id}"
                for f in flags) or "no stuck claims")
            _emit({"stuck": payload}, args.json, human)
            return 1 if flags else 0

        if args.command == "status":
            _emit(store.data, True, json.dumps(store.data, indent=2))
            return 0

    except (ClaimConflict, KeyError, ValueError) as exc:
        print(f"blocked: {exc}", file=sys.stderr)
        return 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
