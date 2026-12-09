"""The event log: every edit is one numbered line in history/events.jsonl. Lines are only ever added.

Each line is plain JSON:  {"seq": 7, "t": "2026-12-09T18:02:11", "kind": "section.edit",
                           "target": "S2", "label": "Moved a corner", "data": {...}}

Design state is never written directly. It is the replay of this log (see sections.py).
Step 4b builds the timeline, restore and undo on top of the same file.
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path


class Log:
    def __init__(self, project_dir: Path):
        self.path = Path(project_dir) / "history" / "events.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def events(self) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text().splitlines():
            if line.strip():
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    break                     # a half-written last line after a crash: ignore it
        return out

    def append(self, kind: str, target: str | None, data: dict, label: str) -> dict:
        ev = self.events()
        e = {"seq": (ev[-1]["seq"] + 1) if ev else 1, "t": datetime.now().isoformat(timespec="seconds"),
             "kind": kind, "target": target, "label": label, "data": data}
        with open(self.path, "a") as f:
            f.write(json.dumps(e, separators=(",", ":")) + "\n")
            f.flush()
            os.fsync(f.fileno())
        return e
