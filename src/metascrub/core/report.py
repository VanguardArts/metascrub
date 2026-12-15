"""Shareable reports: JSON, CSV and a self-contained HTML page."""
from __future__ import annotations

import csv
import html
import io
import json
from pathlib import Path
from typing import Iterable, List

from .model import FileReport

FORMATS = (".html", ".json", ".csv")


def status(rep: FileReport) -> str:
    if rep.error:
        return "error"
    if rep.sanitized:
        return "needs review" if any(f.action == "flag" for f in rep.findings) else "cleaned"
    return "has metadata" if rep.unclean() else "clean"


def to_json(reports: Iterable[FileReport]) -> str:
    return json.dumps({"files": [{"status": status(r), **r.as_dict()} for r in reports]},
                      indent=2, ensure_ascii=False)


def _cell(value) -> str:
    # Metadata is attacker-controlled; stop spreadsheets running it as a formula.
    s = str(value)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def to_csv(reports: Iterable[FileReport]) -> str:
    buf = io.StringIO()
    out = csv.writer(buf)
    out.writerow(["path", "status", "key", "value", "action", "kind", "severity", "error"])
    for r in reports:
        for f in r.findings or [None]:
            row = [f.key, f.value, f.action, f.kind, f.severity] if f else [""] * 5
            out.writerow([_cell(c) for c in (r.path, status(r), *row, r.error or "")])
    return buf.getvalue()


_CSS = """body{font:15px/1.5 system-ui,sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem;
color:#1c1e21;background:#fff}h1{font-size:1.5rem}details{border:1px solid #d8dbe0;border-radius:6px;
margin:.5rem 0;padding:.5rem .8rem}summary{cursor:pointer;overflow-wrap:anywhere}table{width:100%;
border-collapse:collapse;margin:.5rem 0}td,th{text-align:left;padding:.3rem .5rem;border-top:1px solid
#e6e8eb;overflow-wrap:anywhere;vertical-align:top}.critical{color:#b3261e;font-weight:600}
.warning{color:#8a5300}b.error{color:#b3261e}@media(prefers-color-scheme:dark){body{background:#16181b;
color:#e6e8eb}details,td,th{border-color:#3a3e44}.critical,b.error{color:#ff8a80}.warning{color:#ffc069}}"""


def to_html(reports: Iterable[FileReport]) -> str:
    reports = list(reports)
    e = html.escape
    tally = {}
    for r in reports:
        tally[status(r)] = tally.get(status(r), 0) + 1
    parts = ["<!DOCTYPE html><html lang=en><meta charset=utf-8>"
             "<meta name=viewport content='width=device-width'><title>Metascrub report</title>"
             f"<style>{_CSS}</style><h1>Metascrub report</h1><p>{len(reports)} files: "
             + e(", ".join(f"{n} {s}" for s, n in sorted(tally.items()))) + "</p>"]
    for r in reports:
        st = status(r)
        parts.append(f"<details{' open' if r.error or r.unclean() else ''}><summary>"
                     f"<b class='{e(st)}'>{e(st)}</b> {e(r.path)}</summary>")
        if r.error:
            parts.append(f"<p class=critical>{e(r.error)}</p>")
        if r.findings:
            parts.append("<table><tr><th>Item<th>Value<th>Action<th>Type</tr>")
            parts += [f"<tr><td class={e(f.severity)}>{e(f.key)}<td>{e(f.value)}<td>{e(f.action)}"
                      f"<td>{e(f.kind)}</tr>" for f in r.findings]
            parts.append("</table>")
        parts.append("</details>")
    return "".join(parts) + "</html>\n"


def write(reports: List[FileReport], path: str | Path) -> None:
    path = Path(path)
    render = {".html": to_html, ".json": to_json, ".csv": to_csv}.get(path.suffix.lower())
    if render is None:
        raise ValueError(f"report must end in one of {', '.join(FORMATS)}")
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(render(reports))
