import tempfile
import time
import unittest
from pathlib import Path

from agent_guardrails import (
    BudgetGuard,
    BudgetQuote,
    BudgetStatus,
    ClaimConflict,
    ClaimGuard,
    CompletionReport,
    EvidenceItem,
    RelayGuard,
    StateStore,
    validate_report,
)
from agent_guardrails.cli import main as cli_main


class GuardrailTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.state_path = str(Path(self._tmp.name) / "state.json")
        self.store = StateStore(self.state_path)

    def tearDown(self):
        self._tmp.cleanup()


class TestBudget(GuardrailTestCase):
    def test_warn_at_80_and_hard_stop_at_100(self):
        guard = BudgetGuard(self.store)
        guard.quote(BudgetQuote("T-1", estimated_cost=50, cap=100))
        self.assertIs(guard.record_usage("T-1", 79).status, BudgetStatus.OK)
        self.assertIs(guard.record_usage("T-1", 1).status, BudgetStatus.WARN)
        check = guard.record_usage("T-1", 20)
        self.assertIs(check.status, BudgetStatus.HARD_STOP)
        self.assertFalse(check.may_continue)

    def test_approval_raises_cap_but_keeps_usage(self):
        guard = BudgetGuard(self.store)
        guard.quote(BudgetQuote("T-1", estimated_cost=50, cap=100))
        guard.record_usage("T-1", 100)
        check = guard.approve_overrun("T-1", new_cap=150)
        self.assertIs(check.status, BudgetStatus.OK)
        self.assertEqual(check.used, 100)

    def test_quote_rejects_estimate_over_cap(self):
        guard = BudgetGuard(self.store)
        with self.assertRaises(ValueError):
            guard.quote(BudgetQuote("T-1", estimated_cost=120, cap=100))

    def test_usage_without_quote_is_rejected(self):
        guard = BudgetGuard(self.store)
        with self.assertRaises(KeyError):
            guard.record_usage("nope", 1)


class TestClaim(GuardrailTestCase):
    def test_second_claim_conflicts(self):
        guard = ClaimGuard(self.store)
        guard.claim("T-1", "build", "agent-a")
        with self.assertRaises(ClaimConflict):
            guard.claim("T-1", "build", "agent-b")
        # A different stage of the same task is independent.
        guard.claim("T-1", "review", "agent-b")

    def test_duplicate_dispatch_rejected(self):
        guard = ClaimGuard(self.store)
        guard.claim("T-1", "build", "agent-a", dispatch_id="d-42")
        with self.assertRaises(ClaimConflict):
            guard.claim("T-1", "build", "agent-a", dispatch_id="d-42")

    def test_handoff_requires_note_and_transfers_ownership(self):
        guard = ClaimGuard(self.store)
        guard.claim("T-1", "build", "agent-a")
        with self.assertRaises(ValueError):
            guard.handoff("T-1", "build", "agent-a", "agent-b", "  ")
        record = guard.handoff(
            "T-1", "build", "agent-a", "agent-b",
            "parser done, tests failing in test_x",
        )
        self.assertEqual(record["owner"], "agent-b")
        self.assertEqual(
            self.store.data["handoffs"][-1]["note"],
            "parser done, tests failing in test_x",
        )

    def test_release_by_non_owner_rejected(self):
        guard = ClaimGuard(self.store)
        guard.claim("T-1", "build", "agent-a")
        with self.assertRaises(ClaimConflict):
            guard.release("T-1", "build", "agent-b")


class TestEvidence(unittest.TestCase):
    def test_complete_without_tested_is_rejected(self):
        verdict = validate_report(CompletionReport(
            "T-1", tested=[], untested=["everything"],
            claims_complete=True))
        self.assertFalse(verdict.accepted)

    def test_tested_without_location_is_rejected(self):
        verdict = validate_report(CompletionReport(
            "T-1", tested=[EvidenceItem("login works")],
            claims_complete=True))
        self.assertFalse(verdict.accepted)
        self.assertIn("evidence location", verdict.problems[0])

    def test_tested_with_location_passes(self):
        verdict = validate_report(CompletionReport(
            "T-1",
            tested=[EvidenceItem("login works", "tests/test_login.py::test_ok")],
            untested=["password reset flow"],
            claims_complete=True))
        self.assertTrue(verdict.accepted)

    def test_progress_report_without_completion_claim_passes(self):
        verdict = validate_report(CompletionReport(
            "T-1", tested=[], untested=["still building"],
            claims_complete=False))
        self.assertTrue(verdict.accepted)


class TestRelay(GuardrailTestCase):
    def test_stuck_detection_and_relay(self):
        claims = ClaimGuard(self.store)
        relay = RelayGuard(self.store)
        claims.claim("T-1", "build", "agent-a")
        now = time.time()
        self.assertEqual(relay.stuck(timeout_seconds=900, now=now), [])
        flags = relay.stuck(timeout_seconds=900, now=now + 1000)
        self.assertEqual(len(flags), 1)
        self.assertEqual(flags[0].owner, "agent-a")

        record = relay.relay("T-1", "build", "agent-b",
                             "taking over the parser",
                             timeout_seconds=900, now=now + 1000)
        self.assertEqual(record["owner"], "agent-b")
        self.assertIn("relay after", self.store.data["handoffs"][-1]["note"])

    def test_relay_refuses_live_task(self):
        claims = ClaimGuard(self.store)
        relay = RelayGuard(self.store)
        claims.claim("T-1", "build", "agent-a")
        with self.assertRaises(ValueError):
            relay.relay("T-1", "build", "agent-b", "mine now",
                        timeout_seconds=900)


class TestPersistenceAndCli(GuardrailTestCase):
    def test_state_survives_reload(self):
        ClaimGuard(self.store).claim("T-1", "build", "agent-a")
        reloaded = StateStore(self.state_path)
        self.assertIsNotNone(ClaimGuard(reloaded).current("T-1", "build"))

    def test_cli_flow_and_exit_codes(self):
        base = ["--state", self.state_path]
        self.assertEqual(cli_main(base + [
            "budget-quote", "T-1", "--estimate", "50", "--cap", "100"]), 0)
        self.assertEqual(cli_main(base + ["budget-use", "T-1", "100"]), 1)
        self.assertEqual(cli_main(base + [
            "claim", "T-1", "build", "agent-a"]), 0)
        self.assertEqual(cli_main(base + [
            "claim", "T-1", "build", "agent-b"]), 1)
        self.assertEqual(cli_main(base + [
            "evidence-check", "T-1", "--claims-complete",
            "--untested", "all of it"]), 1)
        self.assertEqual(cli_main(base + [
            "evidence-check", "T-1", "--claims-complete",
            "--tested", "unit tests pass::tests/test_guardrails.py"]), 0)
        self.assertEqual(cli_main(base + ["relay-check"]), 0)


if __name__ == "__main__":
    unittest.main()
