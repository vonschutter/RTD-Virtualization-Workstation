# Quick navigation

- `python3 tools/index.py QUERY` finds paths and Python definitions (12 results by default). `python3 tools/index.py --show Window.open_vm` prints one definition. The ignored local index refreshes on lookup. Use `rg -n` for callers and strings.
- In `rtd_vw/`: desktop + navigation own GTK workspaces; console handles SPICE/VNC; hardware + resources edit devices and host resources. Creation flows through wizard → profile/providers → services → transport → target. CLI shares services; store owns history.
- Prefer focused lookups, short diffs and concise test output. Skip generated builds, caches, screenshots and schemas unless relevant. Use `.venv/bin/python -m pytest -q --tb=short` for tests; see TESTING.md for isolated guest checks.
