"""What the bot has already proposed, published or dropped (state/arm_log.json)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_PATH = Path("state/arm_log.json")


class ArmLog:
    def __init__(self, path: str | Path = DEFAULT_PATH):
        self.path = Path(path)

    def load(self) -> list[dict]:
        if not self.path.exists():
            return []
        data = json.loads(self.path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []

    def used_topic_ids(self) -> set[str]:
        return {str(r["topic_id"]) for r in self.load() if r.get("topic_id")}

    def latest(self) -> dict[str, dict]:
        """The most recent record for each topic."""
        latest: dict[str, dict] = {}
        for record in self.load():
            if record.get("topic_id"):
                latest[str(record["topic_id"])] = record
        return latest

    def add(self, topic_id: str, status: str, **extra) -> None:
        records = self.load()
        records.append({
            "topic_id": topic_id,
            "status": status,
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            **extra,
        })
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)
