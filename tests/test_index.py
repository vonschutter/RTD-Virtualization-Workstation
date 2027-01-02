#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  test_index.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Exercise repository search without downloading a model or loading workstation
#::               services.
#:: Value:        Catch regressions in index before deployment.
#:: Usage:        Run from the checkout as a normal user, without sudo.
#:: Examples:     .venv/bin/python -m pytest -q tests/test_index.py
#:: Dependencies: Workstation test environment, pytest and the dependencies in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Exercise repository search without downloading a model or loading workstation services."""

import sqlite3
import subprocess
from contextlib import closing
from types import SimpleNamespace

import pytest

from tools import semantic_index as semantic


def test_semantic_guide_targets_exist():
    # Resolve each documented semantic search target against the checkout.
    topics = semantic.concepts()
    assert topics["rtd_vw/console.py"]["Display.take_over"]

    for path, hints in topics.items():
        source = (semantic.ROOT / path).read_text()
        names = {title for title, _ in semantic.sections(path, source)}
        assert hints.keys() <= names, (path, hints.keys() - names)


def test_nested_sections_and_incomplete_edits():
    # Check nested sections and incomplete edits.
    code = "class App:\n    @staticmethod\n    def run():\n        def job(): pass\n        return job()"
    parts = list(semantic.sections("app.py", code))
    assert [(title, block[0][0]) for title, block in parts] == [
        ("App", 1),
        ("App.run", 2),
        ("App.run.job", 4),
        ("App.run", 5),
    ]
    assert list(semantic.sections("app.py", "def unfinished(")) == [
        ("", [(1, "def unfinished(")])
    ]


def test_incremental_lookup_and_ignores(tmp_path, monkeypatch):
    # Refresh modified entries without indexing ignored artifacts.
    np = pytest.importorskip("numpy")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.setattr(semantic, "ROOT", tmp_path)
    (tmp_path / ".gitignore").write_text("private*\n")
    (tmp_path / "private.py").write_text("secret = 42")
    (tmp_path / "link.py").symlink_to(tmp_path / "private.py")
    (tmp_path / "binary.md").write_bytes(b"a\0b")
    (tmp_path / "usage.md").write_text("# Display\nHow to show a desktop")
    src = tmp_path / "app.py"
    src.write_text("def open_display(): pass\ndef unrelated(): pass")

    class Model:
        tokenizer = SimpleNamespace(
            encode=lambda text, **_: SimpleNamespace(ids=text.split())
        )

        def encode(self, texts):
            # Return deterministic vectors without loading the model.
            return np.array(
                [
                    [1.0, 0.0] if "display" in t or "monitor" in t else [0.0, 1.0]
                    for t in texts
                ]
            )

    model = Model()
    with closing(sqlite3.connect(":memory:")) as db:
        with db:
            stats = semantic.refresh(db, model)
        assert stats["files"] == 3
        assert (
            semantic.search(db, model, "monitor", "code", 1)[0]["title"]
            == "open_display"
        )
        assert semantic.search(db, model, "monitor", "docs", 1)[0]["path"] == "usage.md"
        with db:
            assert semantic.refresh(db, model)["updated"] == 0
        src.write_text("def show_display(): pass")
        (tmp_path / "usage.md").unlink()
        with db:
            stats = semantic.refresh(db, model)
        assert (stats["updated"], stats["removed"]) == (1, 1)
        assert semantic.search(db, model, "monitor", "docs", 1) == []
        assert [
            r["title"] for r in semantic.search(db, model, "monitor", "code", 5)
        ] == ["show_display"]
