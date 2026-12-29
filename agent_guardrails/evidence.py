"""Evidence gate: no "done" without tested evidence and a location.

Agent reports drift toward optimism: "implemented", "fixed", "should work".
The evidence gate forces every completion report into two columns --
actually tested vs. not yet verified -- and requires a pointer to where
the evidence lives (a file, a log, a test run, a screenshot). A report
that claims completion while its tested column is empty, or that lists
tested items without evidence locations, is rejected.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class EvidenceItem:
    claim: str
    evidence_location: str = ""  # file path, log, test name, URL, ...


@dataclass
class CompletionReport:
    task_id: str
    tested: list[EvidenceItem] = field(default_factory=list)
    untested: list[str] = field(default_factory=list)
    claims_complete: bool = False


@dataclass
class EvidenceVerdict:
    task_id: str
    accepted: bool
    problems: list[str]

    def __bool__(self) -> bool:
        return self.accepted


def validate_report(report: CompletionReport) -> EvidenceVerdict:
    problems: list[str] = []

    for item in report.tested:
        if not item.claim.strip():
            problems.append("a tested item has an empty claim")
        if not item.evidence_location.strip():
            problems.append(
                f"tested claim {item.claim!r} has no evidence location; "
                "point to the test, log, or artifact that proves it"
            )

    if report.claims_complete and not report.tested:
        problems.append(
            "report claims completion but the tested column is empty; "
            "untested work must not be reported as done"
        )

    if report.claims_complete and report.untested and not report.tested:
        problems.append(
            "everything is in the untested column; report progress, "
            "not completion"
        )

    return EvidenceVerdict(
        task_id=report.task_id,
        accepted=not problems,
        problems=problems,
    )


def render_report(report: CompletionReport) -> str:
    """Render the two-column report the way a human reviewer reads it."""
    lines = [f"## Report: {report.task_id}", "", "### Tested"]
    if report.tested:
        for item in report.tested:
            lines.append(f"- {item.claim} (evidence: {item.evidence_location})")
    else:
        lines.append("- (nothing tested yet)")
    lines += ["", "### Not yet verified"]
    if report.untested:
        lines += [f"- {item}" for item in report.untested]
    else:
        lines.append("- (none)")
    verdict = validate_report(report)
    lines += ["", f"Evidence gate: {'PASS' if verdict.accepted else 'REJECTED'}"]
    lines += [f"- {p}" for p in verdict.problems]
    return "\n".join(lines)
