# Quick navigation

- For concepts, use `python3 tools/index.py --semantic --scope code -n 4 "describe the behavior"` before opening large files. Omit the scope to include docs, tests and config. See [the semantic map](doc/SEMANTIC_INDEX.md) for entry points and one-time setup. Search is local and automatically refreshes changed files.

- `python3 tools/index.py QUERY` finds paths and Python definitions (12 results by default). `python3 tools/index.py --show Window.open_vm` prints one definition. The ignored local index refreshes on lookup. Use `rg -n` for callers and strings.
- In `rtd_vw/`: desktop + navigation own GTK workspaces; console handles SPICE/VNC; hardware + resources edit devices and host resources. Creation flows through wizard → profile/providers → services → transport → target. CLI shares services; store owns history.
- Prefer focused lookups, short diffs and concise test output. Skip generated builds, caches, screenshots and schemas unless relevant. Use `.venv/bin/python -m pytest -q --tb=short` for tests; see doc/TESTING.md for isolated guest checks.

## Learnings

- For a normal GitHub sync, publish one commit for the changes. Standalone installs follow `master`; do not add a separate revision-pin commit or create `local/*` backup branches. If publishing through the GitHub connector instead of an authenticated Git push, use the staged tree to create the commit once, verify the tree matches, and fast-forward local `master` to that same commit.
