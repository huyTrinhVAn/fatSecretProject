"""Small on-disk cache for fatsecret responses (dev and evals only).

fatsecret Basic terms only allow storing food_id / serving_id long-term, so entries
expire after `ttl_hours` and the folder is git-ignored.
"""

import hashlib
import json
import time
from pathlib import Path


class DiskCache:
    def __init__(self, directory: str | Path, ttl_hours: float = 24):
        self.dir = Path(directory)
        self.ttl = ttl_hours * 3600
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, path: str, params: dict) -> Path:
        key = json.dumps({"path": path, "params": params}, sort_keys=True)
        return self.dir / (hashlib.sha256(key.encode()).hexdigest()[:32] + ".json")

    def get(self, path: str, params: dict) -> dict | None:
        p = self._path(path, params)
        if not p.exists():
            return None
        try:
            entry = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if time.time() - entry.get("stored_at", 0) > self.ttl:
            p.unlink(missing_ok=True)
            return None
        return entry["data"]

    def set(self, path: str, params: dict, data: dict) -> None:
        entry = {"stored_at": time.time(), "path": path, "params": params, "data": data}
        self._path(path, params).write_text(json.dumps(entry), encoding="utf-8")
