"""Unified service — the single entry point for the GUI and CLI.

Cleaning is transactional. The engine works on a private copy next to the
destination, the copy is re-scanned, and only a verified-clean result replaces
the target. A crash, a full disk or an engine bug leaves the original intact,
and a file is never reported as clean unless a fresh scan agrees.
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from ..engines import _finding, audio, document, image, isobmff
from .dispatch import category_for, is_supported
from .model import CompareResult, FileReport, Finding

ProgressCb = Optional[Callable[[int, int, FileReport], None]]

TMP_PREFIX = ".metascrub-"
# Download provenance that desktops attach to the file itself.
_XATTRS = ("user.xdg.origin.url", "user.xdg.referrer.url")


def _new_report(path: Path) -> FileReport:
    return FileReport(path=str(path), format=path.suffix.lstrip(".").lower(),
                      category=category_for(path))


def _process(path: Path, write: bool, audio_opts=None, level: int = 0, seed: int = 0) -> List[Finding]:
    cat = category_for(path)
    if cat == "image":
        return image.process(path, write, level=level, seed=seed)
    if cat == "audio":
        return audio.process(path, write, opts=audio_opts)
    if cat == "video":
        return isobmff.process(path, write)
    if cat == "document":
        return document.process(path, write)
    raise ValueError(f"unsupported file type: {path.suffix or '(none)'}")


def _xattr_findings(path: Path) -> List[Finding]:
    out = []
    if hasattr(os, "getxattr"):
        for name in _XATTRS:
            try:
                value = os.getxattr(path, name).decode("utf-8", "replace")
            except OSError:
                continue
            out.append(_finding(f"file:{name[5:]}", value[:200], "strip", "personal", "warning"))
    return out


def _explain(exc: Exception) -> str:
    if isinstance(exc, (ValueError, OSError)) and str(exc):
        return exc.strerror or str(exc) if isinstance(exc, OSError) else str(exc)
    return f"{type(exc).__name__}: {exc}"


def inspect(path: str | Path, audio_opts=None) -> FileReport:
    path = Path(path)
    rep = _new_report(path)
    try:
        rep.bytes_in = path.stat().st_size
        rep.findings = [f for f in _process(path, False, audio_opts) if f.action != "set"]
        rep.findings += _xattr_findings(path)
    except Exception as exc:          # one bad file must never sink a batch
        rep.error = _explain(exc)
    return rep


def verify(path: str | Path, audio_opts=None) -> FileReport:
    """Re-scan and keep only what makes a file unclean."""
    rep = inspect(path, audio_opts)
    rep.findings = rep.unclean()
    return rep


def _backup_path(path: Path) -> Path:
    out, n = path.with_name(path.name + ".bak"), 1
    while out.exists():
        out, n = path.with_name(f"{path.name}.bak{n}"), n + 1
    return out


def sanitize(path: str | Path, level: int = 0, dry_run: bool = False, audio_opts=None,
             output: str | Path | None = None, backup: bool = False,
             overwrite: bool = False) -> FileReport:
    """Clean one file in place, or into ``output`` leaving the source untouched."""
    src = Path(path)
    rep = _new_report(src)
    tmp: Optional[Path] = None
    try:
        src = src.resolve(strict=True)            # edit the file, not a symlink to it
        stat = src.stat()
        rep.bytes_in = stat.st_size
        dest = Path(output) if output else src
        if output:
            if dest.exists() and dest.samefile(src):
                raise ValueError("output is the source file")
            if dest.exists() and not overwrite:
                raise ValueError(f"output already exists: {dest}")
        found = _process(src, False, audio_opts)
        rep.findings = found + _xattr_findings(src)
        if level and rep.category == "image":
            rep.findings.append(_finding("image:level", f"re-encode at level {level}", "set", "image"))
        if dry_run:
            return rep

        work = bool(level and rep.category == "image") or any(
            f.action in ("strip", "set") for f in rep.findings)
        if not work and not output:
            return rep                             # already clean: leave it alone

        if output:
            dest.parent.mkdir(parents=True, exist_ok=True)
        # mkstemp creates the copy 0600, so nothing is exposed while working.
        fd, name = tempfile.mkstemp(prefix=TMP_PREFIX, suffix=src.suffix, dir=dest.parent)
        os.close(fd)
        tmp = Path(name)
        shutil.copyfile(src, tmp)
        if work:
            done = _process(tmp, True, audio_opts, level, zlib.crc32(src.name.encode("utf-8", "surrogateescape")))
            if level and rep.category == "image":
                rep.findings = [f for f in rep.findings if f.key != "image:level"]
                rep.findings += [f for f in done if f.key == "image:level"]
        left = [f for f in _process(tmp, False, audio_opts) if f.action in ("strip", "set")]
        if left:
            raise ValueError("not written: still present after cleaning: "
                             + ", ".join(sorted({f.key for f in left})[:5]))
        if src.stat().st_mtime_ns != stat.st_mtime_ns or src.stat().st_size != stat.st_size:
            raise ValueError("not written: file changed while it was being cleaned")

        shutil.copymode(src, tmp)
        if hasattr(os, "chown"):
            try:
                os.chown(tmp, stat.st_uid, stat.st_gid)
            except OSError:
                pass
        with open(tmp, "rb+") as fh:
            os.fsync(fh.fileno())
        if backup and not output:
            keep = _backup_path(src)
            shutil.copy2(src, keep)
            rep.backup = str(keep)
        os.replace(tmp, dest)
        tmp = None
        rep.output = str(dest)
        rep.bytes_out = dest.stat().st_size
        rep.sanitized = True
    except Exception as exc:
        rep.error = _explain(exc)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return rep


def compare_file(path: str | Path, level: int = 0, audio_opts=None) -> CompareResult:
    """Real before/after: cleans a throwaway copy and scans the result."""
    path = Path(path)
    before = inspect(path, audio_opts)
    with tempfile.TemporaryDirectory(prefix="metascrub-") as tmp:
        out = Path(tmp) / path.name
        done = sanitize(path, level=level, audio_opts=audio_opts, output=out)
        after = inspect(out, audio_opts) if done.sanitized else _new_report(path)
        after.path, after.error = str(path), done.error or after.error
    return CompareResult(path=str(path), before=before, after=after)


def compare(before: FileReport, after: FileReport) -> CompareResult:
    return CompareResult(path=before.path, before=before, after=after)


# --- file collection -------------------------------------------------------

class Collected:
    """Files found under the requested paths.

    ``unsupported`` matters: a privacy tool that silently ignores a file lets
    people believe it was cleaned.
    """

    def __init__(self):
        self.files: List[Tuple[Path, Path]] = []        # (file, path relative to its root)
        self.unsupported: List[Path] = []
        self.errors: List[FileReport] = []


def collect(paths: Iterable[str | Path], recurse: bool = True, exclude: Iterable[str] = (),
            skip_dir: str | Path | None = None) -> Collected:
    out, seen = Collected(), set()
    patterns = [re.compile(x) for x in exclude]
    skip = Path(skip_dir).resolve() if skip_dir else None

    def add(path: Path, rel: Path):
        if path.name.startswith(TMP_PREFIX) or any(p.search(rel.as_posix()) for p in patterns):
            return
        real = path.resolve()
        if real in seen:
            return
        seen.add(real)
        if is_supported(path):
            out.files.append((path, rel))
        else:
            out.unsupported.append(path)

    def fail(path, message):
        rep = _new_report(Path(path))
        rep.error = message
        out.errors.append(rep)

    for root in map(Path, paths):
        if root.is_file():
            add(root, Path(root.name))
        elif root.is_dir():
            if not recurse:
                continue
            for folder, dirs, names in os.walk(
                    root, onerror=lambda e: fail(e.filename, e.strerror or str(e))):
                dirs[:] = sorted(d for d in dirs if skip is None or (Path(folder) / d).resolve() != skip)
                for name in sorted(names):
                    path = Path(folder) / name
                    if path.is_file() and not path.is_symlink():   # never write outside the tree
                        add(path, path.relative_to(root))
        else:
            fail(root, "no such file or folder")
    return out


def plan_outputs(found: Collected, output_dir: str | Path) -> Dict[Path, Path]:
    """Mirror each input tree under ``output_dir`` without name collisions."""
    plan, used = {}, set()
    for path, rel in found.files:
        target, n = Path(output_dir) / rel, 2
        while str(target).lower() in used:
            target, n = (Path(output_dir) / rel).with_name(f"{rel.stem} ({n}){rel.suffix}"), n + 1
        used.add(str(target).lower())
        plan[path] = target
    return plan


# --- batches ---------------------------------------------------------------

def batch_inspect(paths, recurse: bool = False, workers: Optional[int] = None,
                  progress: ProgressCb = None, exclude=(), **kw) -> List[FileReport]:
    found = collect(paths, recurse, exclude)
    return _run([p for p, _ in found.files], lambda f: inspect(f, **kw), workers, progress) + found.errors


def batch_sanitize(paths, recurse: bool = False, level: int = 0, dry_run: bool = False,
                   workers: Optional[int] = None, progress: ProgressCb = None, exclude=(),
                   output_dir=None, **kw) -> List[FileReport]:
    found = collect(paths, recurse, exclude, skip_dir=output_dir)
    return sanitize_collected(found, level, dry_run, workers, progress, output_dir, **kw)


def sanitize_collected(found: Collected, level: int = 0, dry_run: bool = False, workers=None,
                       progress: ProgressCb = None, output_dir=None,
                       cancel: Optional[threading.Event] = None, **kw) -> List[FileReport]:
    plan = plan_outputs(found, output_dir) if output_dir else {}
    return _run([p for p, _ in found.files],
                lambda f: sanitize(f, level=level, dry_run=dry_run, output=plan.get(f), **kw),
                workers, progress, cancel) + found.errors


def batch_verify(paths, recurse: bool = False, workers: Optional[int] = None,
                 progress: ProgressCb = None, exclude=(), **kw) -> List[FileReport]:
    found = collect(paths, recurse, exclude)
    return _run([p for p, _ in found.files], lambda f: verify(f, **kw), workers, progress) + found.errors


def _run(files, fn, workers=None, progress: ProgressCb = None,
         cancel: Optional[threading.Event] = None) -> List[FileReport]:
    """Run ``fn`` over files; files not started when ``cancel`` is set are skipped."""
    files = list(files)

    def task(path):
        if cancel is not None and cancel.is_set():
            return None
        return fn(path)

    workers = max(1, min(workers or min(8, os.cpu_count() or 2), len(files) or 1))
    results: List[FileReport] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for done, fut in enumerate(as_completed([pool.submit(task, f) for f in files]), 1):
            res = fut.result()
            if res is not None:
                results.append(res)
                if progress:
                    progress(done, len(files), res)
    results.sort(key=lambda r: r.path)
    return results
