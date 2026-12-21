"""Skip the parts of a build whose inputs have not changed.

Each part (classical tables, rapid, blitz, live base, forecast, records) has a
fingerprint of everything it is made from: the source code it runs and the data
files it reads. The fingerprints of the last build are in .cache/parts.json, which
GitHub keeps between runs together with the built site. Same fingerprint and the
output still there: nothing to do.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import time
from pathlib import Path


class Parts:
    def __init__(self, root: Path):
        self.path = root / ".cache" / "parts.json"
        self.old = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.now: dict[str, str] = {}
        self.rebuilt: list[str] = []

    @staticmethod
    def of(*things) -> str:
        """Fingerprint of files, folders (every file in them), functions/classes and values."""
        h = hashlib.sha1()
        for t in things:
            if isinstance(t, Path):
                for f in (sorted(x for x in t.rglob("*") if x.is_file() and not x.name.startswith("_")) if t.is_dir() else [t]):
                    h.update(f.name.encode())
                    h.update(f.read_bytes() if f.exists() else b"-")
            elif inspect.isfunction(t) or inspect.isclass(t):
                h.update(inspect.getsource(t).encode())
            else:
                h.update(repr(t).encode())
        return h.hexdigest()

    def stale(self, name: str, fingerprint: str, *outputs: Path) -> bool:
        self.now[name] = fingerprint
        if self.old.get(name) == fingerprint and all(o.exists() for o in outputs):
            print(f"[{name}] unchanged, kept from the last build")
            return False
        print(f"[{name}] building")
        self._t = time.time()
        return True

    def done(self, name: str) -> None:
        self.old[name] = self.now[name]
        self.rebuilt.append(name)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.old, indent=0))
        print(f"[{name}] built in {time.time() - self._t:.0f}s")
