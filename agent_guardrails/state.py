"""JSON-file persistence for guardrail state.

State is a single JSON document so it can be inspected, diffed, and
committed alongside a project if desired. Writes are atomic (write to a
temp file, then rename) so a crashed agent cannot corrupt the store.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

DEFAULT_STATE_PATH = ".agent-guardrails-state.json"

_EMPTY_STATE: dict[str, Any] = {
    "claims": {},      # "task_id::stage" -> claim record
    "budgets": {},     # task_id -> budget record
    "handoffs": [],    # list of handoff records, oldest first
}


class StateStore:
    """Thread-safe JSON state store with atomic writes."""

    def __init__(self, path: str | Path = DEFAULT_STATE_PATH) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return json.loads(json.dumps(_EMPTY_STATE))
        with self.path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        for key, default in _EMPTY_STATE.items():
            data.setdefault(key, json.loads(json.dumps(default)))
        return data

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(
                dir=str(self.path.parent), suffix=".tmp"
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(self._data, fh, indent=2, ensure_ascii=False)
                    fh.write("\n")
                os.replace(tmp, self.path)
            except BaseException:
                if os.path.exists(tmp):
                    os.unlink(tmp)
                raise

    @property
    def data(self) -> dict[str, Any]:
        return self._data
