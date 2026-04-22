#!/usr/bin/env python3
"""
Ensure every \\includegraphics lives in a figure float with \\centering and
[width=1\\linewidth].

- Bare \\includegraphics → wrap in \\begin{figure}\\centering ... \\end{figure}
- \\begin{figure} ... \\includegraphics without \\centering → insert \\centering
  before the first \\includegraphics in that figure (and before any following ones).
- Every \\includegraphics gets [width=1\\linewidth]: added if missing, or an
  existing width=... key is replaced with width=1\\linewidth.
- Each figure gets \\label{fig:...} derived from the first \\includegraphics
  filename: strip a trailing ``.pdf`` (case-insensitive); replace spaces with
  ``_``. If the float has no \\caption line, ``\\caption{}`` is inserted (empty
  caption is valid and still numbers the figure). The label is placed after the
  last \\caption in the figure. Existing \\label{fig:...} lines in that float are
  replaced; \\ref{fig:...} in the file is updated when the key changes.

Usage:
  python3 fix_includegraphics_figures.py main.tex          # edit in place
  python3 fix_includegraphics_figures.py main.tex --dry-run
  python3 fix_includegraphics_figures.py --all             # all .tex under cwd

Assumes \\includegraphics starts its own line (common in theses). Nested figures
or graphics inside minipage/subfigure are not special-cased.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

BEGIN_FIGURE = re.compile(r"^\s*\\begin\{figure\}(\[[^\]]*\])?\s*$")
END_FIGURE = re.compile(r"^\s*\\end\{figure\}\s*$")
INCLUDEGRAPHICS = re.compile(r"^\s*\\includegraphics\b")
CENTERING = re.compile(r"^\s*\\centering\s*$")
# One line: optional [...], filename {...}, optional % comment
INCLUDE_LINE_RE = re.compile(
    r"^(\s*\\includegraphics)(\[[^\]]*\])?(\{[^}]*\})(\s*(?:%.*)?)$"
)

WIDTH_ONE = r"width=1\linewidth"

LABEL_FIG_LINE = re.compile(r"^\s*\\label\{fig:([^}]+)\}\s*$")
CAPTION_START = re.compile(r"^\s*\\caption(\[[^\]]*\])?\{")


def filename_to_fig_label_slug(brace_inner: str) -> str:
    """Filename from \\includegraphics{...}; drop .pdf only; spaces -> underscore."""
    name = brace_inner.strip()
    if name.lower().endswith(".pdf"):
        name = name[:-4]
    return name.replace(" ", "_")


def extract_slug_from_include_line(line: str) -> str | None:
    m = INCLUDE_LINE_RE.match(line)
    if not m:
        return None
    brace = m.group(3)
    inner = brace[1:-1]
    return filename_to_fig_label_slug(inner)


def leading_indent(line: str) -> str:
    m = re.match(r"^(\s*)", line)
    return m.group(1) if m else ""


def find_figure_ranges(lines: list[str]) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    i = 0
    n = len(lines)
    while i < n:
        if BEGIN_FIGURE.match(lines[i]):
            j = i + 1
            while j < n:
                if END_FIGURE.match(lines[j]):
                    ranges.append((i, j))
                    i = j + 1
                    break
                j += 1
            else:
                i += 1
        else:
            i += 1
    return ranges


def transform_figure_block(block: list[str]) -> tuple[list[str], list[tuple[str, str]], bool]:
    """
    Returns (new_block, ref_pairs, changed).
    ref_pairs are (old_slug, new_slug) for updating \\ref{fig:...} when old != new.
    """
    slug: str | None = None
    for line in block:
        slug = extract_slug_from_include_line(line)
        if slug is not None:
            break
    if not slug:
        return block, [], False

    old_slugs: list[str] = []
    out: list[str] = []
    for line in block:
        m = LABEL_FIG_LINE.match(line)
        if m:
            old_slugs.append(m.group(1))
            continue
        out.append(line)

    last_caption = -1
    first_inc = -1
    for i, line in enumerate(out):
        if first_inc < 0 and INCLUDEGRAPHICS.match(line):
            first_inc = i
        if CAPTION_START.match(line):
            last_caption = i

    if first_inc < 0:
        return block, [], False

    if last_caption < 0:
        ind_inc = leading_indent(out[first_inc])
        caption_line = f"{ind_inc}\\caption{{}}\n"
        out.insert(first_inc + 1, caption_line)
        last_caption = first_inc + 1

    ref_idx = last_caption
    ind = leading_indent(out[ref_idx])
    label_line = f"{ind}\\label{{fig:{slug}}}\n"
    insert_pos = ref_idx + 1
    out.insert(insert_pos, label_line)
    pairs = [(o, slug) for o in old_slugs if o != slug]
    changed = out != block
    return out, pairs, changed


def add_figure_labels(lines: list[str]) -> tuple[list[str], int]:
    blocks = find_figure_ranges(lines)
    new_lines = list(lines)
    ref_map: dict[str, str] = {}
    block_edits = 0

    for start, end in reversed(blocks):
        new_block, pairs, changed = transform_figure_block(new_lines[start : end + 1])
        if changed:
            new_lines[start : end + 1] = new_block
            block_edits += 1
        for old_slug, new_slug in pairs:
            if old_slug != new_slug:
                ref_map[old_slug] = new_slug

    body = "".join(new_lines)
    before_refs = body
    ref_repls = 0
    for old_slug, new_slug in ref_map.items():
        pat = r"\\ref\{fig:" + re.escape(old_slug) + r"\}"
        new_body, n = re.subn(
            pat,
            lambda m, ns=new_slug: "\\ref{fig:" + ns + "}",
            body,
        )
        if n:
            body = new_body
            ref_repls += n

    if body != before_refs:
        new_lines = body.splitlines(keepends=True)

    return new_lines, block_edits + ref_repls


def ensure_includegraphics_width(line: str) -> tuple[str, int]:
    """Return (possibly updated line, number of changes)."""
    m = INCLUDE_LINE_RE.match(line)
    if not m:
        return line, 0
    prefix, opt, fname, tail = m.groups()
    if opt:
        inner = opt[1:-1].strip()
        if re.search(r"\bwidth\s*=", inner):
            new_inner = re.sub(
                r"\bwidth\s*=\s*[^,\]]+",
                lambda _m: "width=1\\linewidth",
                inner,
                count=1,
            )
            new_opt = f"[{new_inner}]"
        else:
            new_inner = f"width=1\\linewidth, {inner}" if inner else "width=1\\linewidth"
            new_opt = f"[{new_inner}]"
    else:
        new_opt = f"[{WIDTH_ONE}]"

    new_line = f"{prefix}{new_opt}{fname}{tail}"
    return new_line, 1 if new_line != line else 0


def process_lines(lines: list[str]) -> tuple[list[str], int]:
    """Return (new_lines, number of changes)."""
    out: list[str] = []
    i = 0
    changes = 0
    in_figure = False
    figure_has_centering = False

    while i < len(lines):
        line = lines[i]

        if BEGIN_FIGURE.match(line):
            in_figure = True
            figure_has_centering = False
            out.append(line)
            i += 1
            continue

        if END_FIGURE.match(line):
            in_figure = False
            figure_has_centering = False
            out.append(line)
            i += 1
            continue

        if in_figure and CENTERING.match(line):
            figure_has_centering = True
            out.append(line)
            i += 1
            continue

        if INCLUDEGRAPHICS.match(line):
            line, wchg = ensure_includegraphics_width(line)
            changes += wchg
            if in_figure:
                if not figure_has_centering:
                    m = re.match(r"^(\s*)", line)
                    ind = m.group(1) if m else "    "
                    out.append(f"{ind}\\centering\n")
                    figure_has_centering = True
                    changes += 1
                out.append(line)
            else:
                m = re.match(r"^(\s*)", line)
                outer = m.group(1) if m else ""
                inner = outer + "    "
                body = line[len(outer) :] if m else line
                if not body.endswith("\n"):
                    body += "\n"
                out.append(f"{outer}\\begin{{figure}}\n")
                out.append(f"{inner}\\centering\n")
                out.append(f"{inner}{body}")
                out.append(f"{outer}\\end{{figure}}\n")
                changes += 1
            i += 1
            continue

        out.append(line)
        i += 1

    return out, changes


def process_file(path: Path, dry_run: bool) -> int:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=False)
    lines = [ln + "\n" for ln in lines]
    lines, c1 = process_lines(lines)
    lines, c2 = add_figure_labels(lines)
    changes = c1 + c2
    if changes == 0:
        return 0
    body = "".join(lines)
    if not dry_run:
        path.write_text(body, encoding="utf-8", newline="\n")
    print(f"{path}: {changes} change(s)" + (" (dry-run)" if dry_run else ""))
    return changes


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Centered figures, [width=1\\linewidth], and \\label{fig:filename} from graphics."
    )
    ap.add_argument("files", nargs="*", type=Path, help="TeX files (default: main.tex here)")
    ap.add_argument("--all", action="store_true", help="Process all .tex under current directory")
    ap.add_argument("--dry-run", action="store_true", help="Print what would change, do not write")
    ap.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="Root for --all (default: script directory)",
    )
    args = ap.parse_args()

    if args.all:
        paths = sorted(args.root.rglob("*.tex"))
    elif args.files:
        paths = args.files
    else:
        default = Path(__file__).resolve().parent / "main.tex"
        paths = [default] if default.exists() else []

    if not paths:
        print("No files to process.", file=sys.stderr)
        sys.exit(1)

    total = 0
    for p in paths:
        if not p.exists():
            print(f"Skip (missing): {p}", file=sys.stderr)
            continue
        total += process_file(p.resolve(), args.dry_run)

    if total == 0:
        print("No changes needed.")


if __name__ == "__main__":
    main()
