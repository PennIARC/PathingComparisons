#!/usr/bin/env python3
"""Inline data.json, replays.json and js/*.js into template.html -> docs/test-history.html.

Usage: python3 docs/showcase/build.py [--out PATH]
Fails if a placeholder is missing or duplicated, or if the output is over 16 MB.
Missing optional inputs (charts_late.js, player.js, data.json, replays.json) get empty stubs and a warning.
"""
import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIMIT = 16 * 1024 * 1024

# placeholder -> (source path, kind, required)
SLOTS = {
    "__DATA__": (HERE / "data.json", "json", False),
    "__REPLAYS__": (HERE / "replays.json", "json", False),
    "__JS_CORE__": (HERE / "js" / "core.js", "js", True),
    "__JS_EARLY__": (HERE / "js" / "charts_early.js", "js", True),
    "__JS_LATE__": (HERE / "js" / "charts_late.js", "js", False),
    "__JS_PLAYER__": (HERE / "js" / "player.js", "js", False),
}


def load(path: Path, kind: str, required: bool) -> str:
    if not path.exists():
        if required:
            sys.exit(f"build.py: missing required file {path}")
        print(f"build.py: WARNING {path.name} not found, inserting an empty stub", file=sys.stderr)
        return "null" if kind == "json" else f"/* {path.name} not built yet */"
    text = path.read_text(encoding="utf-8")
    if kind == "json":
        # validate and re-serialise compactly
        text = json.dumps(json.loads(text), separators=(",", ":"), ensure_ascii=False)
    if kind == "json":
        # a literal "</" inside a <script> could close it early; in JSON "<\/" is always a valid escape
        return text.replace("</", "<\\/")
    # In JS a blanket "</" -> "<\/" breaks regex literals such as /</g, so only escape what can end the
    # script element: "</script" (any case) and "<!--".
    text = re.sub(r"</(?=script)", r"<\\/", text, flags=re.IGNORECASE)
    return text.replace("<!--", "<\\!--")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE.parent / "test-history.html"))
    args = ap.parse_args()

    html = (HERE / "template.html").read_text(encoding="utf-8")
    for ph in SLOTS:
        n = html.count(ph)
        if n != 1:
            sys.exit(f"build.py: placeholder {ph} appears {n} times in template.html (need exactly 1)")

    # Replace in one pass over the template so inserted content is never re-scanned.
    parts = {ph: load(*spec) for ph, spec in SLOTS.items()}
    out = []
    i = 0
    while i < len(html):
        hit = next((ph for ph in SLOTS if html.startswith(ph, i)), None)
        if hit:
            out.append(parts[hit])
            i += len(hit)
        else:
            j = min((html.find(ph, i) for ph in SLOTS if html.find(ph, i) != -1), default=len(html))
            out.append(html[i:j])
            i = j
    result = "".join(out)

    size = len(result.encode("utf-8"))
    if size > LIMIT:
        sys.exit(f"build.py: output is {size / 1e6:.1f} MB, over the 16 MB limit")
    Path(args.out).write_text(result, encoding="utf-8")
    print(f"build.py: wrote {args.out} ({size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
