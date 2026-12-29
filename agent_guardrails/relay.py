"""Timeout relay: stuck tasks get flagged for a new owner, with context.

An agent that stops making progress rarely says so; it just goes quiet
while holding the claim lock. The relay guard compares each claim's last
progress timestamp against a timeout. Anything past the line is flagged
as needing relay, together with the information the next owner needs:
who held it, since when, which dispatch, and the latest handoff note.
Flagging is automatic; the actual handoff still goes through
ClaimGuard.handoff so ownership is never silently stolen.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from .claim import ClaimGuard
from .state import StateStore

DEFAULT_TIMEOUT_SECONDS = 15 * 60  # 15 minutes without progress


@dataclass
class RelayFlag:
    task_id: str
    stage: str
    owner: str
    dispatch_id: str
    idle_seconds: float
    last_handoff_note: str | None


class RelayGuard:
    def __init__(self, store: StateStore) -> None:
        self._store = store
        self._claims = ClaimGuard(store)

    def stuck(
        self,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        now: float | None = None,
    ) -> list[RelayFlag]:
        """Return claims with no progress for longer than the timeout."""
        now = time.time() if now is None else now
        flags: list[RelayFlag] = []
        for record in self._claims.all_claims():
            idle = now - record["last_progress_at"]
            if idle > timeout_seconds:
                flags.append(
                    RelayFlag(
                        task_id=record["task_id"],
                        stage=record["stage"],
                        owner=record["owner"],
                        dispatch_id=record["dispatch_id"],
                        idle_seconds=idle,
                        last_handoff_note=self._latest_note(
                            record["task_id"], record["stage"]
                        ),
                    )
                )
        return flags

    def relay(
        self,
        task_id: str,
        stage: str,
        to_owner: str,
        note: str,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        now: float | None = None,
    ) -> dict:
        """Hand a stuck task to a new owner, recording why.

        Refuses to relay a task that is still making progress -- relay is
        for stuck work, not for stealing live work.
        """
        current = self._claims.current(task_id, stage)
        if current is None:
            raise ValueError(f"{task_id!r} stage {stage!r} is not claimed")
        now = time.time() if now is None else now
        idle = now - current["last_progress_at"]
        if idle <= timeout_seconds:
            raise ValueError(
                f"{task_id!r} stage {stage!r} progressed {idle:.0f}s ago "
                f"(timeout {timeout_seconds:.0f}s); not stuck, not relaying"
            )
        full_note = (
            f"[relay after {idle:.0f}s idle, previous owner "
            f"{current['owner']!r}, dispatch {current['dispatch_id']!r}] {note}"
        )
        return self._claims.handoff(
            task_id, stage, current["owner"], to_owner, full_note
        )

    def _latest_note(self, task_id: str, stage: str) -> str | None:
        for entry in reversed(self._store.data["handoffs"]):
            if entry["task_id"] == task_id and entry["stage"] == stage:
                return entry["note"]
        return None
