"""Claim lock: one owner per task per stage, no duplicate dispatch.

Multi-agent pipelines fail in a predictable way: two agents pick up the
same task, burn budget twice, and overwrite each other's work. The claim
lock makes ownership explicit:

- A (task_id, stage) pair can be claimed by exactly one owner at a time.
- Every dispatch carries a unique dispatch_id, so a retried dispatch of
  work that is already running is rejected instead of duplicated.
- Relay is a two-step handoff: the current owner releases with a handoff
  note, then the next owner claims. The lock is never silently stolen.
"""

from __future__ import annotations

import time
import uuid

from .state import StateStore


class ClaimConflict(Exception):
    """Raised when a task stage is already claimed or dispatch is a duplicate."""


def _key(task_id: str, stage: str) -> str:
    return f"{task_id}::{stage}"


class ClaimGuard:
    def __init__(self, store: StateStore) -> None:
        self._store = store

    def claim(
        self,
        task_id: str,
        stage: str,
        owner: str,
        dispatch_id: str | None = None,
    ) -> dict:
        """Claim a task stage for an owner. Raises ClaimConflict if taken."""
        claims = self._store.data["claims"]
        key = _key(task_id, stage)
        existing = claims.get(key)
        if existing is not None:
            if dispatch_id is not None and existing["dispatch_id"] == dispatch_id:
                raise ClaimConflict(
                    f"duplicate dispatch {dispatch_id!r}: {task_id!r} stage "
                    f"{stage!r} is already running under {existing['owner']!r}"
                )
            raise ClaimConflict(
                f"{task_id!r} stage {stage!r} is already claimed by "
                f"{existing['owner']!r} (dispatch {existing['dispatch_id']!r}); "
                "wait for release or arrange a handoff instead of "
                "dispatching a second copy"
            )
        record = {
            "task_id": task_id,
            "stage": stage,
            "owner": owner,
            "dispatch_id": dispatch_id or uuid.uuid4().hex[:12],
            "claimed_at": time.time(),
            "last_progress_at": time.time(),
        }
        claims[key] = record
        self._store.save()
        return record

    def heartbeat(self, task_id: str, stage: str, owner: str) -> dict:
        """Record progress so the relay guard does not flag the task."""
        record = self._owned(task_id, stage, owner)
        record["last_progress_at"] = time.time()
        self._store.save()
        return record

    def release(
        self,
        task_id: str,
        stage: str,
        owner: str,
        handoff_note: str | None = None,
    ) -> dict:
        """Release a claim. A handoff note is stored for the next owner."""
        record = self._owned(task_id, stage, owner)
        del self._store.data["claims"][_key(task_id, stage)]
        if handoff_note is not None:
            self._store.data["handoffs"].append(
                {
                    "task_id": task_id,
                    "stage": stage,
                    "from_owner": owner,
                    "note": handoff_note,
                    "released_at": time.time(),
                    "dispatch_id": record["dispatch_id"],
                }
            )
        self._store.save()
        return record

    def handoff(
        self,
        task_id: str,
        stage: str,
        from_owner: str,
        to_owner: str,
        note: str,
    ) -> dict:
        """Relay: release with a note, then claim for the next owner.

        The note is required -- a relay without context forces the next
        owner to redo discovery work, which is how pipelines quietly
        double-spend.
        """
        if not note.strip():
            raise ValueError("handoff requires a non-empty note")
        self.release(task_id, stage, from_owner, handoff_note=note)
        return self.claim(task_id, stage, to_owner)

    def current(self, task_id: str, stage: str) -> dict | None:
        return self._store.data["claims"].get(_key(task_id, stage))

    def all_claims(self) -> list[dict]:
        return list(self._store.data["claims"].values())

    def _owned(self, task_id: str, stage: str, owner: str) -> dict:
        record = self.current(task_id, stage)
        if record is None:
            raise ClaimConflict(f"{task_id!r} stage {stage!r} is not claimed")
        if record["owner"] != owner:
            raise ClaimConflict(
                f"{task_id!r} stage {stage!r} is owned by "
                f"{record['owner']!r}, not {owner!r}"
            )
        return record
