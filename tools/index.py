#!/usr/bin/env python3
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  index.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Find repository files and Python definitions without loading the application.
#:: Value:        Locate definitions before opening large files.
#:: Usage:        Run from the checkout; updates the local search cache.
#:: Examples:     python3 tools/index.py --show Window.open_vm
#:: Dependencies: Python 3 and Git.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Find repository files and Python definitions without loading the application."""

import argparse
import ast
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".repo-index.json"


def symbols(nodes, prefix=""):
    """Collect Python declarations with their source positions."""

    for node in nodes:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            name = prefix + node.name
            yield name, node.lineno, node.end_lineno
            yield from symbols(node.body, name + ".")


def index():
    """Refresh the local path and symbol cache."""
    try:
        old = json.loads(CACHE.read_text())
    except (OSError, ValueError):
        old = {}
    files = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
    )
    result = {}

    for name in sorted(os.fsdecode(files).split("\0")):
        path = ROOT / name
        if not path.is_file() or path.is_symlink() or path == CACHE:
            continue
        stat = path.stat()
        stamp = [stat.st_mtime_ns, stat.st_size]
        if old.get(name, {}).get("stamp") == stamp:
            result[name] = old[name]
            continue
        definitions = []
        if path.suffix == ".py":
            try:
                definitions = list(symbols(ast.parse(path.read_bytes(), name).body))
            except SyntaxError as exc:
                print(f"{name}:{exc.lineno}: {exc.msg}")
                continue
        result[name] = {"stamp": stamp, "symbols": definitions}

    if result != old:
        with tempfile.NamedTemporaryFile("w", dir=ROOT, delete=False) as tmp:
            json.dump(result, tmp, separators=(",", ":"))
        os.replace(tmp.name, CACHE)
    return result


def main():
    """Display matching files or the requested definition."""
    if "--semantic" in sys.argv[1:]:
        script = Path(__file__).with_name("semantic_index.py")
        sys.argv.remove("--semantic")
        os.execv(sys.executable, [sys.executable, "-I", str(script), *sys.argv[1:]])
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Use --semantic --help for local natural-language search.",
    )
    parser.add_argument(
        "query", nargs="?", help="file path or qualified name substring"
    )
    parser.add_argument("-n", "--limit", type=int, default=12)
    parser.add_argument(
        "--show", action="store_true", help="print one exact definition"
    )
    args = parser.parse_args()
    files = index()
    if not args.query:
        print(
            f"{len(files)} files, {sum(len(f['symbols']) for f in files.values())} definitions"
        )
        return
    query = args.query.casefold()
    matches = []

    for path, entry in files.items():
        if query in path.casefold() and not args.show:
            matches.append((1, path, 0, 0, ""))

        for name, start, end in entry["symbols"]:
            qualified = name.casefold()
            if query in qualified:
                rank = (
                    0
                    if query == qualified
                    else 1
                    if qualified.endswith("." + query)
                    else 2
                )
                matches.append((rank, path, start, end, name))

    matches.sort()
    if not matches and not args.show:
        print("No file or definition matched. Try rg -in for text or call sites.")
        return
    if args.show:
        exact = [m for m in matches if m[0] == 0]
        if len(exact) != 1:
            parser.error(
                "use a unique, exact qualified name; search without --show first"
            )
        _, path, start, end, _ = exact[0]
        print(
            "".join((ROOT / path).read_text().splitlines(True)[start - 1 : end]), end=""
        )
        return

    for _, path, start, end, name in matches[: max(0, args.limit)]:
        print(f"{path}:{start}-{end} {name}" if name else path)

    if len(matches) > args.limit:
        print(f"{len(matches)} matches; narrow the query or increase -n.")


if __name__ == "__main__":
    main()
