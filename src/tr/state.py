"""Saved state with all-or-nothing commits (spec B2, B9).

Every commit writes a complete new version directory, then switches a single CURRENT
pointer. A crash before the switch leaves the old state intact. A commit names the version
it started from; if someone else committed meanwhile it fails instead of merging
(fast-forward only), so two overlapping runs can never both write.

In production this directory is the private ops repo's working copy; git history keeps the
past, so only the last few versions are kept on disk.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

KEEP_VERSIONS = 3
LOCK_STALE_SECONDS = 300  # a commit never takes this long; an older lock is left by a crashed run


class StaleState(RuntimeError):
    """Another run committed since this run started. The run must stop, not merge."""


class StateStore:
    def __init__(self, root: Path, lock_stale_seconds: float = LOCK_STALE_SECONDS):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock_stale_seconds = lock_stale_seconds

    # ------------------------------------------------------------ reading
    def version(self) -> int:
        cur = self.root / "CURRENT"
        return int(cur.read_text()) if cur.exists() else 0

    def _dir(self, n: int) -> Path:
        return self.root / f"v{n:06d}"

    def read(self, name: str, default: Any = None, version: Optional[int] = None) -> Any:
        n = self.version() if version is None else version
        path = self._dir(n) / name
        return json.loads(path.read_text()) if path.exists() else default

    def read_lines(self, name: str, version: Optional[int] = None) -> List[Dict[str, Any]]:
        n = self.version() if version is None else version
        path = self._dir(n) / name
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]

    def names(self, version: Optional[int] = None) -> List[str]:
        d = self._dir(self.version() if version is None else version)
        return sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_file()) if d.exists() else []

    # ------------------------------------------------------------ writing
    def _acquire(self) -> Path:
        lock = self.root / "LOCK"
        for _ in range(2):
            try:
                os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                return lock
            except FileExistsError:
                if time.time() - lock.stat().st_mtime > self.lock_stale_seconds:
                    lock.unlink(missing_ok=True)  # left behind by a crashed run
                    continue
                raise StaleState("Another run is committing right now. Stopping instead of overlapping.") from None
        raise StaleState("Could not take the commit lock.")

    def commit(self, expected_version: int, writes: Optional[Dict[str, Any]] = None,
               appends: Optional[Dict[str, List[Dict[str, Any]]]] = None) -> int:
        """Replace files in ``writes`` (JSON) and append records to JSON-lines files."""
        lock = self._acquire()
        try:
            current = self.version()
            if expected_version != current:
                raise StaleState(f"State moved from version {expected_version} to {current} while this run "
                                 "was working. Stopping instead of overwriting.")
            for orphan in self.root.glob("v[0-9]*"):  # left by a run that crashed before switching
                if int(orphan.name[1:]) > current:
                    shutil.rmtree(orphan, ignore_errors=True)
            new = current + 1
            tmp = self.root / f".tmp-{new:06d}-{os.getpid()}"
            shutil.rmtree(tmp, ignore_errors=True)
            if self._dir(current).exists():
                shutil.copytree(self._dir(current), tmp)
            else:
                tmp.mkdir()
            for name, data in (writes or {}).items():
                path = tmp / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(data, sort_keys=True, indent=1))
            for name, records in (appends or {}).items():
                path = tmp / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a") as fh:
                    for r in records:
                        fh.write(json.dumps(r, sort_keys=True) + "\n")
            os.rename(tmp, self._dir(new))
            pointer = self.root / f"CURRENT.tmp-{os.getpid()}"
            pointer.write_text(str(new))
            os.replace(pointer, self.root / "CURRENT")  # the single atomic switch
            self._prune(new)
            return new
        finally:
            lock.unlink(missing_ok=True)

    def _prune(self, newest: int) -> None:
        for n in range(1, newest - KEEP_VERSIONS + 1):
            shutil.rmtree(self._dir(n), ignore_errors=True)
        for leftover in self.root.glob(".tmp-*"):
            shutil.rmtree(leftover, ignore_errors=True)
