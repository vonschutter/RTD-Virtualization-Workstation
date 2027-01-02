#!/usr/bin/env python3
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  semantic_index.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Build and search a private, incremental code and documentation index using local
#::               MiniLM embeddings.
#:: Value:        Find related code even when a query uses different terminology.
#:: Usage:        Run through the local index after model setup.
#:: Examples:     python3 tools/index.py --semantic --scope code "guest console"
#:: Dependencies: Python 3 and the encoder described in doc/SEMANTIC_INDEX.md.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Build and search a private, incremental code and documentation index using local MiniLM embeddings."""

import argparse
import ast
import hashlib
import importlib.util
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import urllib.request
import venv
from collections import Counter
from contextlib import closing
from itertools import groupby
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / ".repo-semantic.sqlite3"
CACHE = (
    Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    / "rtd-vw/semantic-index"
)
ENV = CACHE / f"py{sys.version_info.major}.{sys.version_info.minor}"
MODEL = CACHE / "minilm"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
ASSETS = {
    "tokenizer.json": "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037",
    "onnx/model_quint8_avx2.onnx": "b941bf19f1f1283680f449fa6a7336bb5600bdcd5f84d10ddc5cd72218a0fd21",
}
SETUP = "python3 tools/index.py --semantic --setup"
KINDS = ("code", "docs", "tests", "config")


def setup():
    """Only explicit setup can use the network. Never upload queries or source."""
    MODEL.mkdir(parents=True, exist_ok=True)
    python = ENV / "bin/python"
    pip = (
        Path(sys.executable)
        if importlib.util.find_spec("pip")
        else ROOT / ".venv/bin/python"
    )
    if not pip.is_file():
        raise SystemExit(
            "Install python3-pip or run setup from a virtual environment with pip."
        )
    venv.create(ENV, with_pip=False, symlinks=True)
    subprocess.run(
        [
            pip,
            "-m",
            "pip",
            "--python",
            python,
            "install",
            "--only-binary=:all:",
            "numpy>=2.1,<3",
            "onnxruntime==1.24.4",
            "tokenizers==0.22.2",
        ],
        check=True,
    )

    for name, digest in ASSETS.items():
        dest = MODEL / Path(name).name
        if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() == digest:
            continue
        url = f"https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/{REVISION}/{name}"
        with urllib.request.urlopen(url, timeout=90) as response:
            data = response.read(25_000_000)
        if hashlib.sha256(data).hexdigest() != digest:
            raise SystemExit(f"Unexpected checksum for {name}; refusing to load it.")
        with tempfile.TemporaryDirectory(dir=MODEL) as tmp:
            part = Path(tmp) / "asset"
            part.write_bytes(data)
            part.replace(dest)


def documents():
    """Respect Git ignores and avoid generated files, binaries and symlinks."""
    names = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
    )

    for name in sorted(set(os.fsdecode(names).split("\0"))):
        path = ROOT / name
        if path.suffix not in {
            ".py",
            ".sh",
            ".md",
            ".yaml",
            ".yml",
            ".toml",
            ".css",
            ".desktop",
            ".json",
        } and name not in {"rtd-workstation", "rtd_vw/ssh-strict", ".gitignore"}:
            continue
        if (
            not path.is_file()
            or path.resolve() != path
            or path.stat().st_size > 1024**2
        ):
            continue
        raw = path.read_bytes()
        if b"\0" in raw:
            continue
        try:
            yield name, raw.decode("utf-8")
        except UnicodeDecodeError:
            continue


def kind(path):
    """Classify a repository path for scoped searches."""
    if path.startswith("tests/"):
        return "tests"
    if path.endswith(".md"):
        return "docs"
    if path.endswith((".py", ".sh")) or path in {
        "rtd-workstation",
        "rtd_vw/ssh-strict",
    }:
        return "code"
    return "config"


def sections(path, source):
    """Assign each line to its innermost symbol or heading without duplicating whole classes."""
    lines = source.splitlines()
    labels = [""] * len(lines)
    if path.endswith(".py"):
        try:
            tree = ast.parse(source, path)
        except SyntaxError:
            tree = None  # Still index work in progress as text.

        def visit(node, parent=""):
            """Walk nested declarations while retaining qualified names."""
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                parent = parent + "." + node.name if parent else node.name
                first = min([node.lineno] + [d.lineno for d in node.decorator_list]) - 1
                labels[first : node.end_lineno] = [parent] * (node.end_lineno - first)

            for child in ast.iter_child_nodes(node):
                visit(child, parent)

        if tree:
            visit(tree)
    elif path.endswith(".md"):
        title = ""

        for i, line in enumerate(lines):
            if line.startswith("#"):
                title = line.lstrip("# ").strip()
            labels[i] = title

    elif kind(path) == "code":
        title = ""

        for i, line in enumerate(lines):
            match = re.match(r"^(\w+)\(\)\s*\{", line)
            if match:
                title = match[1]
            labels[i] = title
            if line.rstrip() == "}":
                title = ""

    for title, indices in groupby(range(len(lines)), key=labels.__getitem__):
        positions = [i for i in indices if lines[i].strip()]
        if positions:
            yield title, [(i + 1, lines[i]) for i in positions]


def words(text):
    """Expose snake_case, CamelCase and dotted names to prose searches."""
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


def concepts():
    """Link the human-readable map to code without hard-coding line numbers."""
    guide = ROOT / "doc/SEMANTIC_INDEX.md"
    result = {}
    if guide.is_file() and guide.resolve() == guide:

        for line in guide.read_text().splitlines():
            if line.startswith("| ") and line.count("|") == 3:
                _, topic, links, _ = line.split("|")

                for symbol, path in re.findall(r"\[([\w.]+)\]\(([^)]+)\)", links):
                    result.setdefault(path.removeprefix("../"), {})[symbol] = topic.strip()

    return result


def chunks(path, source, tokenizer, hints):
    """Split source sections into searchable passages."""

    for title, lines in sections(path, source):
        prefix = words(f"{Path(path).stem} {title}")[:120]
        if title in hints:
            prefix = hints[title] + ". " + prefix
        first = last = 0
        body = []
        count = 0

        for line_no, line in lines:
            text = words(line)
            if not text:
                continue
            # Keep long functions searchable beyond the model's first window.
            ids = tokenizer.encode(text, add_special_tokens=False).ids

            for offset in range(0, len(ids), 180):
                piece = ids[offset : offset + 180]
                if body and count + len(piece) > 180:
                    yield title, first, last, prefix + ": " + " ".join(body)
                    body = []
                    count = 0
                if not body:
                    first = line_no
                last = line_no
                body.append(text if len(ids) <= 180 else tokenizer.decode(piece))
                count += len(piece)

        if body:
            yield title, first, last, prefix + ": " + " ".join(body)


class Encoder:
    def __init__(self):
        """Load the local tokenizer and model."""
        import onnxruntime as ort
        from tokenizers import Tokenizer

        for name, digest in ASSETS.items():
            if (
                hashlib.sha256((MODEL / Path(name).name).read_bytes()).hexdigest()
                != digest
            ):
                raise SystemExit(f"Model checksum mismatch. Run {SETUP}")

        self.tokenizer = Tokenizer.from_file(str(MODEL / "tokenizer.json"))
        self.tokenizer.no_padding()
        self.tokenizer.no_truncation()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        self.session = ort.InferenceSession(
            str(MODEL / "model_quint8_avx2.onnx"),
            options,
            providers=["CPUExecutionProvider"],
        )

    def encode(self, texts):
        """Encode search text into comparable vectors."""
        import numpy as np

        encoded = [self.tokenizer.encode(text).ids[:256] for text in texts]
        ids = np.zeros((len(encoded), max(map(len, encoded))), dtype=np.int64)

        for i, tokens in enumerate(encoded):
            ids[i, : len(tokens)] = tokens

        mask = (ids != 0).astype(np.int64)
        hidden = self.session.run(
            None,
            {
                "input_ids": ids,
                "attention_mask": mask,
                "token_type_ids": np.zeros_like(ids),
            },
        )[0]
        pooled = (hidden * mask[:, :, None].astype(np.float32)).sum(axis=1)
        return pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12)


def refresh(db, encoder, rebuild=False):
    """One transaction replaces changed files and removes deleted chunks."""
    db.execute("pragma foreign_keys=on")
    db.execute("create table if not exists files(path text primary key, digest text)")
    db.execute("""create table if not exists chunks(
        path text references files(path) on delete cascade, kind text, title text,
        start integer, end integer, body text, vector blob)""")
    db.execute("create index if not exists by_path on chunks(path)")
    db.execute("begin immediate")
    old = dict(db.execute("select path,digest from files"))
    changed = 0
    topics = concepts()

    for path, source in documents():
        hints = topics.get(path, {})
        digest = hashlib.sha256(
            (REVISION + ":2:" + json.dumps(hints) + source).encode()
        ).hexdigest()
        if old.pop(path, None) == digest and not rebuild:
            continue
        changed += 1
        db.execute("delete from files where path=?", (path,))
        db.execute("insert into files values(?,?)", (path, digest))
        parts = sorted(
            chunks(path, source, encoder.tokenizer, hints), key=lambda c: len(c[-1])
        )

        for i in range(0, len(parts), 16):
            batch = parts[i : i + 16]
            vectors = encoder.encode([c[-1] for c in batch])
            db.executemany(
                "insert into chunks values(?,?,?,?,?,?,?)",
                [
                    (path, kind(path), *part, v.astype("<f4").tobytes())
                    for part, v in zip(batch, vectors, strict=True)
                ],
            )

    db.executemany("delete from files where path=?", [(path,) for path in old])
    return {
        "files": db.execute("select count(*) from files").fetchone()[0],
        "passages": db.execute("select count(*) from chunks").fetchone()[0],
        "updated": changed,
        "removed": len(old),
    }


def search(db, encoder, query, scope, limit):
    """Blend vector similarity with rare terms and exact symbol matches."""
    import numpy as np

    rows = db.execute(
        "select path,title,start,end,body,vector from chunks where (?='all' or kind=?)",
        (scope, scope),
    ).fetchall()
    if not rows:
        return []
    matrix = np.frombuffer(b"".join(row[-1] for row in rows), dtype="<f4").reshape(
        len(rows), -1
    )
    similarities = matrix @ encoder.encode([query])[0]
    terms = set(words(query).split())
    hits = [terms.intersection(row[4].split()) for row in rows]
    df = Counter(t for match in hits for t in match)
    weights = {t: math.log((1 + len(rows)) / (1 + n)) for t, n in df.items()}
    total = sum(weights.values()) or 1
    ranked = []

    for row, similarity, match in zip(rows, similarities, hits, strict=True):
        path, title, start, end, _, _ = row
        exact = bool(title) and title.casefold() == query.casefold()
        score = (
            float(similarity)
            + 0.30 * sum(weights[t] for t in match) / total
            + int(exact)
        )
        ranked.append((score, path, title, start, end))

    seen = set()
    results = []

    for score, path, title, start, end in sorted(ranked, reverse=True):
        if (path, title) in seen:
            continue
        seen.add((path, title))
        results.append(
            dict(path=path, start=start, end=end, title=title, score=round(score, 4))
        )
        if len(results) >= limit:
            break

    return results


def main():
    """Update the semantic index and run the requested search."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query", nargs="?")
    parser.add_argument(
        "--setup",
        action="store_true",
        help="install isolated search dependencies and verified model",
    )
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--scope", choices=("all", *KINDS), default="all")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("-n", "--limit", type=int, default=6)
    args = parser.parse_args()
    if args.limit < 1 or (args.query is not None and not words(args.query)):
        parser.error("Use a positive result limit and a nonempty search phrase.")
    os.umask(0o077)
    if args.setup:
        setup()
    if Path(sys.prefix) != ENV:
        python = ENV / "bin/python"
        if not python.is_file():
            raise SystemExit(f"Semantic index not configured. Run {SETUP}")
        os.execv(
            python,
            [str(python), "-I", __file__, *(s for s in sys.argv[1:] if s != "--setup")],
        )
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    try:
        encoder = Encoder()
    except (ImportError, FileNotFoundError) as exc:
        raise SystemExit(f"{exc}. Run {SETUP}") from None
    with closing(sqlite3.connect(DATABASE, timeout=120)) as db:
        with db:
            stats = refresh(db, encoder, args.rebuild)
        results = (
            search(db, encoder, args.query, args.scope, args.limit)
            if args.query
            else None
        )
    if args.json:
        print(json.dumps(results if results is not None else stats, ensure_ascii=False))
    elif results is None:
        print(", ".join(f"{n} {k}" for k, n in stats.items()))
    else:

        for row in results:
            print(f"{row['path']}:{row['start']}-{row['end']} {row['title']}".rstrip())


if __name__ == "__main__":
    main()
