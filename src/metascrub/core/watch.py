"""Polling folder watcher shared by the GUI and CLI (no extra dependency)."""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import service

Signature = Tuple[int, int]


class FolderWatcher:
    """Reports files that are new or changed since the watch began.

    A file is handed over only once its size and mtime are unchanged between two
    polls, so downloads and exports in progress are not touched half-written.
    """

    def __init__(self, path: str | Path, skip_dir: Optional[str | Path] = None, exclude=()):
        self.path, self.skip_dir, self.exclude = Path(path), skip_dir, exclude
        if not self.path.is_dir():
            raise ValueError(f"not a folder: {path}")
        self.known = self._snapshot()
        self.pending: Dict[Path, Signature] = {}

    @staticmethod
    def _signature(path: Path) -> Optional[Signature]:
        try:
            st = path.stat()
        except OSError:
            return None
        return st.st_mtime_ns, st.st_size

    def _snapshot(self) -> Dict[Path, Signature]:
        found = service.collect([self.path], exclude=self.exclude, skip_dir=self.skip_dir)
        sigs = {p: self._signature(p) for p, _ in found.files}
        return {p: s for p, s in sigs.items() if s}

    def poll(self) -> List[Path]:
        now = self._snapshot()
        changed = {p: s for p, s in now.items() if self.known.get(p) != s}
        ready = [p for p, s in changed.items() if self.pending.get(p) == s]
        self.pending = {p: s for p, s in changed.items() if p not in ready}
        self.known = {p: s for p, s in self.known.items() if p in now}
        self.known.update({p: now[p] for p in ready})
        return sorted(ready)

    def mark_seen(self, path: Path) -> None:
        """Call after modifying a file, so the change is not reported back."""
        sig = self._signature(path)
        if sig:
            self.known[path] = sig
