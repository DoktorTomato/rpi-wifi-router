#!/usr/bin/env python3
"""Dev helper: render config/default.json + config/local.json into build/out/."""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from manager.core.document import load_json, merge_patch  # noqa: E402
from manager.core.render import render  # noqa: E402
from manager.core.validate import prepare  # noqa: E402
from manager.errors import ConfigError  # noqa: E402

MARKER = ".rendered-by-render.py"


def write_tree(files, out: Path) -> None:
    # Start clean, but only wipe a folder this script created itself.
    if out.exists() and any(out.iterdir()):
        if not (out / MARKER).exists():
            raise SystemExit("refusing to overwrite %s: it was not created by render.py" % out)
        shutil.rmtree(str(out))
    out.mkdir(parents=True, exist_ok=True)
    (out / MARKER).write_text("safe to delete: output of scripts/render.py\n")
    for f in files:
        target = out / f.path.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(f.content)
        target.chmod(f.perms)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", default=str(ROOT / "config" / "default.json"))
    ap.add_argument("--local", default=str(ROOT / "config" / "local.json"))
    ap.add_argument("--out", default=str(ROOT / "build" / "out"))
    ap.add_argument("--check", action="store_true", help="validate only")
    args = ap.parse_args()

    try:
        doc = load_json(Path(args.config))
        if Path(args.local).exists():
            doc = merge_patch(doc, load_json(Path(args.local)))
        doc = prepare(doc)
    except ConfigError as exc:
        print("Config is invalid:", file=sys.stderr)
        for problem in exc.problems:
            print("  - %s" % problem, file=sys.stderr)
        return 2
    if args.check:
        print("Config OK.")
        return 0
    files = render(doc)
    write_tree(files, Path(args.out))
    print("Rendered %d files for %s mode into %s" % (len(files), doc["active_mode"], args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
