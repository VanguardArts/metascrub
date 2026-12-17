"""Command-line interface: scan / clean / verify / watch / update."""
from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path
from typing import List, Optional

from . import __version__
from .core import report, service, updater
from .core.watch import FolderWatcher
from .engines.audio import CREDIT_FIELDS, AudioOptions, Credits

EXIT_OK, EXIT_UNCLEAN, EXIT_ERROR = 0, 1, 2
_MARK = {"strip": "-", "set": "+", "keep": "=", "flag": "!", "review": "?"}


def _audio_opts(args) -> AudioOptions:
    return AudioOptions(
        credits=Credits(**{f: getattr(args, f, None) for f in CREDIT_FIELDS}),
        remove_cover_art=not args.keep_cover_art,
        remove_unset_credits=getattr(args, "remove_unset_credits", False),
        extra_signatures=args.signature,
    )


def _regex(value: str) -> str:
    try:
        re.compile(value)
    except re.error as exc:
        raise argparse.ArgumentTypeError(f"invalid regex: {exc}") from None
    return value


def _report_path(value: str) -> str:
    if Path(value).suffix.lower() not in report.FORMATS:
        raise argparse.ArgumentTypeError(f"must end in one of {', '.join(report.FORMATS)}")
    return value


def _add_common(p, multi=True):
    if multi:
        p.add_argument("path", nargs="+", help="Files or folder trees to process.")
        p.add_argument("--json", action="store_true", help="Emit JSON.")
        p.add_argument("--report", metavar="FILE", type=_report_path,
                       help="Also write a report (.html, .json or .csv).")
        p.add_argument("--workers", type=int, default=None,
                       help="Parallel worker count (default: min(8, CPU count)).")
    p.add_argument("--exclude", action="append", default=[], type=_regex, metavar="REGEX",
                   help="Skip files whose relative path matches (repeatable).")
    p.add_argument("--signature", action="append", default=[],
                   help="Extra audio provenance signature to hunt (repeatable).")
    p.add_argument("--keep-cover-art", action="store_true",
                   help="Treat embedded audio cover art as wanted.")


def _add_clean(p):
    p.add_argument("--apply", action="store_true",
                   help="Actually write changes (default is a dry run).")
    p.add_argument("-o", "--output", metavar="DIR",
                   help="Write cleaned copies here and leave the originals untouched.")
    p.add_argument("--overwrite", action="store_true",
                   help="Replace files that already exist in --output.")
    p.add_argument("--backup", action="store_true",
                   help="Keep each original as NAME.bak (it still contains the metadata).")
    p.add_argument("--level", type=int, default=0, choices=[0, 1, 2, 3],
                   help="Image level: 0 = lossless strip, 1-3 = re-encode, increasingly lossy.")
    for name in CREDIT_FIELDS:
        p.add_argument("--" + name.replace("_", "-"), help=f"Audio credit: {name.replace('_', ' ')}.")
    p.add_argument("--remove-unset-credits", action="store_true",
                   help="Remove audio credit tags that have no replacement value.")


def _build_parser():
    ap = argparse.ArgumentParser(prog="metascrub",
                                 description="Inspect, remove and verify file metadata.")
    ap.add_argument("--version", action="version", version=f"metascrub {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    _add_common(sub.add_parser("scan", help="Inspect metadata without modifying."))

    cp = sub.add_parser("clean", help="Strip metadata (and set audio credits).")
    _add_common(cp)
    _add_clean(cp)

    _add_common(sub.add_parser("verify", help="Exit 1 if any removable metadata remains."))

    wp = sub.add_parser("watch", help="Watch a folder and scan (or clean) new files.")
    wp.add_argument("path", help="Folder to watch.")
    _add_common(wp, multi=False)
    _add_clean(wp)
    wp.add_argument("--interval", type=float, default=2.0, help="Seconds between polls (default 2).")

    up = sub.add_parser("update", help="Check for a new version and install it.")
    up.add_argument("--check", action="store_true",
                    help="Only check; exit 1 if a new version is available.")
    up.add_argument("-y", "--yes", action="store_true", help="Install without asking.")
    up.add_argument("--mode", choices=updater.MODES,
                    help="Set when the GUI checks for updates, and exit. "
                         "'off' also disables this command.")
    return ap


def _update(args) -> int:
    try:
        if args.mode:
            updater.set_mode(args.mode)
            print(f"Update checks: {args.mode}")
            return EXIT_OK
        install = updater.detect()
        update = updater.check(install)
        if update is None:
            print(f"metascrub {__version__} is the newest version.")
            return EXIT_OK
        print(f"metascrub {update.version} is available (you have {__version__}).\n{update.page}")
        if not update.name:
            print(updater.howto(install))
            return EXIT_UNCLEAN if args.check else EXIT_OK
        if args.check:
            return EXIT_UNCLEAN
        if not args.yes:
            if not sys.stdin.isatty():
                print("Run again with --yes to install it.")
                return EXIT_OK
            if input("Install it now? [y/N] ").strip().lower() not in ("y", "yes"):
                return EXIT_OK
        print(f"Downloading {update.name} ({update.size / 1e6:.1f} MB)...", flush=True)
        if updater.apply(update, target=install):
            print("The installer is running and will finish the update.")
        else:
            print(f"Updated to metascrub {update.version}.")
        return EXIT_OK
    except (updater.UpdateError, OSError) as exc:
        print(f"metascrub: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.")
        return EXIT_ERROR


def _print_file(r):
    print(f"{r.path}  [{r.format}]  {report.status(r)}"
          + (f" -> {r.output}" if r.output and r.output != r.path else ""))
    if r.error:
        print(f"  ERROR: {r.error}")
    for f in r.findings:
        sev = " !!" if f.severity == "critical" and f.action in ("strip", "flag") else ""
        print(f"  {_MARK.get(f.action, '?')} {f.key:<28} [{f.action}]  {f.value}{sev}")


def _print_summary(results, found, dry_run):
    errors = sum(1 for r in results if r.error)
    strip = sum(1 for r in results for f in r.findings if f.action == "strip")
    cleaned = sum(1 for r in results if r.sanitized)
    gps = sum(1 for r in results if any(f.kind == "location" and f.action == "strip" for f in r.findings))
    print(f"\nSummary: {len(results)} files, {strip} removable items"
          + (f", {gps} with location data" if gps else "")
          + (f", {cleaned} written" if cleaned else "") + (f", {errors} failed" if errors else "") + ".")
    if found.unsupported:
        kinds = sorted({p.suffix.lower() or "(none)" for p in found.unsupported})
        print(f"NOT CHECKED: {len(found.unsupported)} file(s) of unsupported type: {', '.join(kinds)}")
    if dry_run:
        print("DRY RUN — no files modified. Re-run with --apply to write.")


def _watch(args, opts) -> int:
    watcher = FolderWatcher(args.path, skip_dir=args.output, exclude=args.exclude)
    mode = "cleaning" if args.apply else "scanning (use --apply to clean)"
    print(f"Watching {args.path}, {mode} new and changed files. Ctrl+C to stop.", flush=True)
    try:
        while True:
            for path in watcher.poll():
                out = Path(args.output) / path.relative_to(watcher.path) if args.output else None
                _print_file(service.sanitize(
                    path, level=args.level, dry_run=not args.apply, audio_opts=opts,
                    output=out, backup=args.backup, overwrite=args.overwrite))
                watcher.mark_seen(path)
                sys.stdout.flush()
            time.sleep(max(0.1, args.interval))
    except KeyboardInterrupt:
        print("\nStopped.")
        return EXIT_OK


def main(argv: Optional[List[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):      # metadata can hold any character
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    if args.command == "update":
        return _update(args)
    opts = _audio_opts(args)
    output = getattr(args, "output", None)
    if output and args.backup:
        parser.error("--backup is only for in-place cleaning; --output already keeps the originals")

    if args.command == "watch":
        try:
            return _watch(args, opts)
        except ValueError as exc:
            print(f"metascrub: {exc}", file=sys.stderr)
            return EXIT_ERROR

    found = service.collect(args.path, exclude=args.exclude, skip_dir=output)
    files = [p for p, _ in found.files]
    dry_run = args.command == "clean" and not args.apply
    if args.command == "clean":
        results = service.sanitize_collected(
            found, args.level, dry_run, args.workers, output_dir=output, audio_opts=opts,
            backup=args.backup, overwrite=args.overwrite)
    else:
        fn = service.verify if args.command == "verify" else service.inspect
        results = service._run(files, lambda f: fn(f, opts), args.workers) + found.errors

    if args.report:
        try:
            report.write(results, args.report)
        except OSError as exc:
            print(f"metascrub: cannot write report: {exc}", file=sys.stderr)
            return EXIT_ERROR
    unclean = sum(1 for r in results if r.unclean())
    failed = any(r.error for r in results)
    if args.json:
        import json
        print(json.dumps({"dry_run": args.command != "clean" or dry_run,
                          "unsupported": [str(p) for p in found.unsupported],
                          **json.loads(report.to_json(results))}, indent=2))
    elif args.command == "verify":
        for r in results:
            if r.error or r.findings:
                _print_file(r)
        if found.unsupported:
            _print_summary(results, found, False)
        if not results:
            print("verify: nothing to check — no supported files found.")
        elif failed:
            print("verify: INCOMPLETE — some files could not be checked.")
        else:
            print(f"verify: FAILED — metadata remains in {unclean} file(s)." if unclean
                  else f"verify: OK — {len(results)} file(s) clean.")
    else:
        for r in results:
            _print_file(r)
        _print_summary(results, found, dry_run)

    if failed or (args.command == "verify" and not results):
        return EXIT_ERROR
    return EXIT_UNCLEAN if args.command == "verify" and unclean else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
