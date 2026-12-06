#!/usr/bin/env python3
"""Zero-token deterministic helper CLI for agents and humans.

Subcommands:
  pdf-page       Extract text or PNG images for specific PDF page ranges (using pdftotext/pdftoppm)
  contact-sheet  Combine multiple images into a single 2x3/grid SVG sheet for single-read inspection
  tail-errors    Extract error/failure excerpts and tail lines from a build or test log
  log-read       Print a compact Markdown digest from the server-wide shared log
  log-add        Append a structured note/decision/lesson to the server-wide shared log
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ERROR_LINE = re.compile(r"(error|fail|failed|exception|traceback|assertionerror|ng:|panic:|fatal:)", re.I)


def default_data_dir() -> Path:
    env = os.environ.get("OMNI_DATA_DIR")
    return Path(env) if env else ROOT / "data"


def cmd_pdf_page(args: argparse.Namespace) -> int:
    pdf = Path(args.pdf)
    if not pdf.is_file():
        print(f"PDF not found: {pdf}", file=sys.stderr)
        return 2
    end = args.end or args.start
    if args.png:
        out_dir = Path(args.png)
        out_dir.mkdir(parents=True, exist_ok=True)
        if not shutil.which("pdftoppm"):
            print("pdftoppm is not installed", file=sys.stderr)
            return 1
        prefix = out_dir / pdf.stem
        subprocess.run(["pdftoppm", "-png", "-r", str(args.dpi), "-f", str(args.start), "-l", str(end),
                        str(pdf), str(prefix)], check=True)
        for produced in sorted(out_dir.glob(f"{pdf.stem}-*.png")):
            print(produced)
        return 0
    if not shutil.which("pdftotext"):
        print("pdftotext is not installed", file=sys.stderr)
        return 1
    proc = subprocess.run(["pdftotext", "-f", str(args.start), "-l", str(end), str(pdf), "-"],
                          capture_output=True, text=True, check=True)
    text = proc.stdout.strip()
    if args.max_chars and len(text) > args.max_chars:
        text = text[:args.max_chars] + f"\n… ({len(text) - args.max_chars} chars omitted)"
    print(text)
    return 0


def cmd_contact_sheet(args: argparse.Namespace) -> int:
    images = [Path(p) for p in args.images if Path(p).is_file()]
    if not images:
        print("No existing images given", file=sys.stderr)
        return 2
    cols = max(1, args.cols)
    cell_w, cell_h, pad, label_h = args.cell_width, args.cell_height, 12, 22
    rows = (len(images) + cols - 1) // cols
    width = cols * cell_w + (cols + 1) * pad
    height = rows * (cell_h + label_h) + (rows + 1) * pad
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
             '<rect width="100%" height="100%" fill="#f8fafc"/>']
    for idx, img in enumerate(images):
        row, col = divmod(idx, cols)
        x = pad + col * (cell_w + pad)
        y = pad + row * (cell_h + label_h + pad)
        mime = mimetypes.guess_type(img.name)[0] or "image/png"
        b64 = base64.b64encode(img.read_bytes()).decode("ascii")
        parts.append(f'<rect x="{x}" y="{y}" width="{cell_w}" height="{cell_h + label_h}" rx="6" fill="#ffffff" stroke="#cbd5e1"/>')
        parts.append(f'<image x="{x + 4}" y="{y + 4}" width="{cell_w - 8}" height="{cell_h - 8}" preserveAspectRatio="xMidYMid meet" href="data:{mime};base64,{b64}"/>')
        parts.append(f'<text x="{x + 8}" y="{y + cell_h + 15}" font-family="sans-serif" font-size="12" fill="#334155">{html.escape(img.name[:48])}</text>')
    parts.append("</svg>\n")
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(parts), encoding="utf-8")
    print(out)
    return 0


def cmd_tail_errors(args: argparse.Namespace) -> int:
    text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    picked: set[int] = set()
    for idx, line in enumerate(lines):
        if ERROR_LINE.search(line):
            for near in range(max(0, idx - 2), min(len(lines), idx + 4)):
                picked.add(near)
    tail_start = max(0, len(lines) - args.lines)
    for idx in range(tail_start, len(lines)):
        picked.add(idx)
    ordered = sorted(picked)[-args.max_lines:]
    out = []
    prev = -2
    for idx in ordered:
        if idx > prev + 1 and out:
            out.append("…")
        out.append(f"{idx + 1}: {lines[idx]}")
        prev = idx
    print("\n".join(out))
    return 0


def cmd_log_read(args: argparse.Namespace) -> int:
    sys.path.insert(0, str(ROOT))
    from omniws import shared_log

    entries = shared_log.query(Path(args.data_dir), project=args.project, kind=args.kind, q=args.q, limit=args.limit)
    if args.json:
        print(json.dumps(entries, ensure_ascii=False, indent=2))
    else:
        print(shared_log.compact_markdown(entries, max_chars=args.max_chars))
    return 0


def cmd_log_add(args: argparse.Namespace) -> int:
    sys.path.insert(0, str(ROOT))
    from omniws import shared_log

    entry = shared_log.append(
        Path(args.data_dir),
        kind=args.kind,
        title=args.title,
        summary=args.summary,
        project=args.project,
        source=args.source,
        tags=[t.strip() for t in (args.tags or "").split(",") if t.strip()],
    )
    print(json.dumps(entry, ensure_ascii=False))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Zero-token deterministic helpers for OmniLLMWorkspace")
    sub = parser.add_subparsers(dest="command", required=True)

    p_pdf = sub.add_parser("pdf-page", help="Extract text or PNG for a specific PDF page range")
    p_pdf.add_argument("pdf")
    p_pdf.add_argument("start", type=int)
    p_pdf.add_argument("end", type=int, nargs="?")
    p_pdf.add_argument("--png", help="Output directory for PNG pages instead of text")
    p_pdf.add_argument("--dpi", type=int, default=144)
    p_pdf.add_argument("--max-chars", type=int, default=8000)
    p_pdf.set_defaults(func=cmd_pdf_page)

    p_sheet = sub.add_parser("contact-sheet", help="Combine images into one SVG contact sheet")
    p_sheet.add_argument("output")
    p_sheet.add_argument("images", nargs="+")
    p_sheet.add_argument("--cols", type=int, default=3)
    p_sheet.add_argument("--cell-width", type=int, default=360)
    p_sheet.add_argument("--cell-height", type=int, default=240)
    p_sheet.set_defaults(func=cmd_contact_sheet)

    p_err = sub.add_parser("tail-errors", help="Extract compact error blocks and tail from a log")
    p_err.add_argument("file", help="Path to log file, or - for stdin")
    p_err.add_argument("--lines", type=int, default=20)
    p_err.add_argument("--max-lines", type=int, default=80)
    p_err.set_defaults(func=cmd_tail_errors)

    p_lr = sub.add_parser("log-read", help="Read compact digest of shared log")
    p_lr.add_argument("--data-dir", default=str(default_data_dir()))
    p_lr.add_argument("--project", default=None)
    p_lr.add_argument("--kind", default=None)
    p_lr.add_argument("--q", default="")
    p_lr.add_argument("--limit", type=int, default=15)
    p_lr.add_argument("--max-chars", type=int, default=2000)
    p_lr.add_argument("--json", action="store_true")
    p_lr.set_defaults(func=cmd_log_read)

    p_la = sub.add_parser("log-add", help="Append note/decision/lesson to shared log")
    p_la.add_argument("--data-dir", default=str(default_data_dir()))
    p_la.add_argument("--kind", choices=("note", "decision", "lesson"), default="lesson")
    p_la.add_argument("--title", required=True)
    p_la.add_argument("--summary", default="")
    p_la.add_argument("--project", default=None)
    p_la.add_argument("--source", default="agent")
    p_la.add_argument("--tags", default="")
    p_la.set_defaults(func=cmd_log_add)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
