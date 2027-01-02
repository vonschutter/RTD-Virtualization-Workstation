# Quick navigation

- For concepts, use `python3 tools/index.py --semantic --scope code -n 4 "describe the behavior"` before opening large files. Omit the scope to include docs, tests and config. See [the semantic map](doc/SEMANTIC_INDEX.md) for entry points and one-time setup. Search is local and automatically refreshes changed files.
- `python3 tools/index.py QUERY` finds paths and Python definitions (12 results by default). `python3 tools/index.py --show Window.open_vm` prints one definition. The ignored local index refreshes on lookup. Use `rg -n` for callers and strings.
- In `rtd_vw/`: desktop + navigation own GTK workspaces; console handles SPICE/VNC; hardware + resources edit devices and host resources. Creation flows through wizard → profile/providers → services → transport → target. CLI shares services; store owns history.
- Prefer focused lookups, short diffs and concise test output. Skip generated builds, caches, screenshots and schemas unless relevant. Use `.venv/bin/python -m pytest -q --tb=short` for tests; see doc/TESTING.md for isolated guest checks.

# RTD script documentation

Every script must start with a documentation header explaining its purpose, what it does, why it is useful, how to use it, practical examples, dependencies and any guidance (including privileges, side effects and unattended behavior where applicable). Keep it current when changing the script. Use the language's native comment or module docstring format, after any required shebang or launcher preamble.

For Bash, follow the RTD OEM bundle manager's `#::` banner in Core (`modules/oem-bundle-manager.mod/rtd-oem-bundle-manager`): tool name and platform, Author(s), Version, Purpose, Value, Usage, Examples and Dependencies. For example, show both interactive and unattended invocation and explain which operations request administrator access.

## Learnings

- For a normal GitHub sync, publish one commit for the changes. Standalone installs follow `master`; do not add a separate revision-pin commit or create `local/*` backup branches. If publishing through the GitHub connector instead of an authenticated Git push, use the staged tree to create the commit once, verify the tree matches, and fast-forward local `master` to that same commit.

### Suite-wide change review and readability

- Before every change, assess its impact across the RTD suite. Trace callers, shared functions, installers, generated media, update and rollback paths, and standalone and managed applications. Verify affected integrations and document any remaining risk.
- Document every suite script for a beginner and an AI maintainer. Explain the problem, why this approach was chosen, where the script fits in the architecture, and how inputs, privileges, state and failures pass between components. Explain non-obvious decisions beside the code, not just in the header.
- In Bash use eight spaces per indentation level, never tabs. Preserve literal formatting inside heredocs and generated file content. Separate loops (including for), case statements and other logical blocks with at least one blank line.
