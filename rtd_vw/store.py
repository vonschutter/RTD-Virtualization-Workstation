#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  store.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Persist host settings and task history so detached jobs survive UI restarts.
#:: Value:        Recover job progress after the desktop session closes.
#:: Usage:        Use through the installed rtd-vw command as a regular user.
#:: Examples:     rtd-vw host list
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Persist host settings and task history so detached jobs survive UI restarts."""

import json
import os
import re
import sqlite3
import subprocess
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path

from . import background, transport

ROOT = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "rtd-vw"
SCRIPTS = ROOT / "scripts"
PROFILES = ROOT / "profiles"
SCHEMA_VERSION = 2


def initialize(c):
    """Create the local history schema."""
    # Check the on-disk version, not a process flag: CLI and GUI can start together.
    if c.execute("pragma user_version").fetchone()[0] >= SCHEMA_VERSION:
        return
    with c:
        c.execute("begin immediate")
        version = c.execute("pragma user_version").fetchone()[0]
        if version >= SCHEMA_VERSION:
            return
        if version == 0:

            for sql in (
                "create table if not exists prefs(k text primary key,v text)",
                "create table if not exists tasks(id integer primary key,started real,updated real,host text,label text,state text,detail text,job text,uri text)",
                "create table if not exists deployments(task integer primary key,vm_uuid text not null)",
                "create table if not exists hosts(name text primary key,uri text)",
                "insert or ignore into hosts values('local','qemu:///system')",
                "create index if not exists active_tasks on tasks(state,uri) where job is not null",
            ):
                c.execute(sql)

        # Version 1 shipped both with and without clone_source. Preserve existing
        # clone guards, journal offsets and summaries when upgrading either layout.
        columns = {row[1] for row in c.execute("pragma table_info(tasks)")}
        if "cursor" not in columns:
            c.execute("alter table tasks add column cursor integer not null default 0")
        if "latest" not in columns:
            c.execute("alter table tasks add column latest text not null default ''")
            c.execute("update tasks set latest=coalesce(substr(detail,-512),'')")
        if "clone_source" not in columns:
            c.execute("alter table tasks add column clone_source text")
        c.execute(f"pragma user_version={SCHEMA_VERSION}")


@contextmanager
def db():
    """Open the workstation database."""

    for path in (ROOT, SCRIPTS):
        if not path.is_dir():
            path.mkdir(parents=True, exist_ok=True, mode=0o700)

    # A busy worker must not block GTK for the full background timeout.
    timeout = 0.2 if threading.current_thread() is threading.main_thread() else 10
    with closing(sqlite3.connect(ROOT / "history.db", timeout=timeout)) as c, c:
        c.row_factory = sqlite3.Row
        initialize(c)
        yield c


class DesktopPreferences:
    """Keep GTK reads in memory and serialize preference transactions off GTK."""

    def __init__(self, executor, on_error):
        """Initialize preference storage and pending changes."""
        self.executor = executor
        self.on_error = on_error
        self.lock = threading.Lock()
        self.pending = {}
        self.scheduled = False
        with db() as c:
            self.cache = dict(
                c.execute(
                    "select k,v from prefs where k not glob 'backup:*' and k not glob 'notes:*'"
                )
            )

    def save(self, values):
        """Queue a preference change for persistence."""
        with self.lock:
            self.cache.update(values)
            self.pending.update(values)
            if not self.scheduled:
                self.scheduled = True
                self.executor.submit(self.flush)

    def flush(self):
        """Commit pending settings to storage."""

        while True:
            with self.lock:
                if not self.pending:
                    self.scheduled = False
                    return
                values, self.pending = self.pending, {}
            try:
                _write_preferences(values)
                # Notes may be large. Keep only not-yet-persisted edits in memory.
                with self.lock:

                    for key in values:
                        if key.startswith("notes:") and key not in self.pending:
                            self.cache.pop(key, None)

            except sqlite3.Error as exc:
                self.on_error(f"Could not save workstation preferences: {exc}")


_desktop = None


@contextmanager
def desktop_preferences(on_error):
    """Only the GTK process uses this cache. Drain pending writes on normal exit."""
    global _desktop
    with ThreadPoolExecutor(
        max_workers=1, thread_name_prefix="rtd-preferences"
    ) as executor:
        _desktop = DesktopPreferences(executor, on_error)
        try:
            yield
        finally:
            _desktop = None


def get(key, default=None):
    """Read a preference with its fallback."""
    desktop = _desktop
    if desktop and not key.startswith("backup:"):
        with desktop.lock:
            value = desktop.cache.get(key)
        if value is not None:
            return json.loads(value)
        if not key.startswith("notes:"):
            return default
    with db() as c:
        row = c.execute("select v from prefs where k=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default


def put(key, value):
    """Store a single preference."""
    put_many({key: value})


def put_many(values):
    """Store related preferences together."""
    encoded = {k: json.dumps(v) for k, v in values.items()}
    desktop = _desktop
    if desktop and threading.current_thread() is threading.main_thread():
        desktop.save(encoded)
    else:
        _write_preferences(encoded)


def _write_preferences(encoded):
    """Write the selected preference values to the database."""
    with db() as c:
        c.executemany("insert or replace into prefs values(?,?)", encoded.items())


def local_paths():
    """Resolve workstation data paths for this account."""
    return dict(
        definitions=str(PROFILES), iso=str(Path.home() / "Virtual-DVDs" / "Downloaded")
    ) | get("local-paths", {})


def profiles():
    """Read the saved deployment profiles."""
    return Path(local_paths()["definitions"])


def hosts():
    """Load registered host connections."""
    with db() as c:
        return dict(c.execute("select * from hosts"))


def host_labels():
    """Read user-assigned host labels."""
    with db() as c:
        return {
            key.removeprefix("host-label:"): json.loads(value)
            for key, value in c.execute(
                "select k,v from prefs where k glob 'host-label:*'"
            )
        }


def add(name, uri):
    """Record a new task in history."""
    if not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", name):
        raise ValueError("Invalid host alias")
    transport.address(uri)
    with db() as c:
        c.execute("insert into hosts values(?,?)", (name, uri))


def edit_host(host, original, uri, offline, display_name=None):
    """Keep the alias and historical task endpoints stable across edits."""
    transport.address(uri)
    with db() as c:
        changed = c.execute(
            "update hosts set uri=? where name=? and uri=?", (uri, host, original)
        )
        if not changed.rowcount:
            raise ValueError("This connection has changed. Reopen it before editing.")
        values = {}
        if display_name is not None:
            values["host-label:" + host] = json.dumps(display_name)
        if offline is not None:
            values["offline"] = json.dumps(sorted(offline))
        c.executemany("insert or replace into prefs values(?,?)", values.items())
    desktop = _desktop
    if desktop:
        with desktop.lock:
            desktop.cache.update(values)


def start(host, label, job=None, *, vm_uuid=None, uri=None, clone_source=None):
    """Mark the task as running."""
    now = time.time()
    uri = uri or hosts()[host]
    with db() as c:
        if clone_source:
            c.execute("begin immediate")
            if c.execute(
                "select 1 from tasks where uri=? and clone_source=? and state='running'",
                (uri, clone_source),
            ).fetchone():
                raise ValueError("A copy of this source is already in progress")
        task = c.execute(
            "insert into tasks(started,updated,host,label,state,detail,job,uri,latest,clone_source) values(?,?,?,?,?,?,?,?,?,?)",
            (
                now,
                now,
                host,
                label,
                "running",
                "Starting",
                job,
                uri,
                "Starting",
                clone_source,
            ),
        ).lastrowid
        if vm_uuid:
            c.execute("insert into deployments values(?,?)", (task, vm_uuid))
        return task


def copying(uri, uid):
    """Record the transfer phase of a task."""
    with db() as c:
        return bool(
            c.execute(
                "select 1 from tasks where uri=? and clone_source=? and state='running'",
                (uri, uid),
            ).fetchone()
        )


def finish(i, state, detail, updated=None):
    """Store the final task outcome."""
    with db() as c:
        c.execute(
            "update tasks set updated=?,state=?,detail=?,latest=? where id=?",
            (
                updated or time.time(),
                state,
                detail,
                detail.splitlines()[-1] if detail else "",
                i,
            ),
        )


def tasks(i=None, *, summary=False):
    """List task history for the requested view."""
    with db() as c:
        fields = (
            "id,started,updated,host,label,state,latest as detail,job,uri"
            if summary
            else "tasks.*"
        )
        query = f"select {fields}, deployments.vm_uuid from tasks left join deployments on tasks.id=deployments.task"
        rows = c.execute(
            query + (" order by id desc limit 200" if i is None else " where id=?"),
            () if i is None else (i,),
        )
        return [dict(row) for row in rows]


def _apply_events(row, batch):
    """Advance the journal and its cursor atomically, even with concurrent CLI polls."""
    offset = row["cursor"]
    now = time.time()
    if batch is None:
        if now - row["started"] < 120:
            return
        warning = "No target journal. Check the host before resubmitting."
    elif batch == "unreadable":
        warning = "Cannot read the target journal. Check the host."
    else:
        start, end, lines, active, age = batch
        if lines:
            if any(
                len(line) != 3
                or line[1] not in ("running", "completed", "cancelled", "failed")
                or not isinstance(line[2], str)
                for line in lines
            ):
                raise ValueError("Invalid target event")
            entries = [
                time.strftime("%H:%M:%S", time.localtime(t)) + "  " + msg
                for t, _, msg in lines
            ]
            with db() as c:
                c.execute(
                    """update tasks set updated=?,state=?,latest=?,cursor=?,
                    detail=case when ?=0 then ? else detail || char(10) || ? end
                    where id=? and cursor=? and state in ('running','unconfirmed')""",
                    (
                        lines[-1][0],
                        lines[-1][1],
                        entries[-1],
                        end,
                        start,
                        "\n".join(entries),
                        "\n".join(entries),
                        row["id"],
                        offset,
                    ),
                )
            return
        if active or age < 120:
            if active and row["latest"] == "Unable to poll target; reconnecting":
                _warn(row, "Target reconnected · waiting for progress", "running")
            return
        warning = "Worker not detected. Inspect the guest and target before retrying."
    _warn(row, warning, "unconfirmed")


def _warn(row, message, state):
    """Report a synchronization problem."""
    if row["latest"] == message and row["state"] == state:
        return
    with db() as c:
        c.execute(
            """update tasks set state=?,latest=?,detail=detail || char(10) || ?
                     where id=? and cursor=? and state=? and latest<>?""",
            (state, message, message, row["id"], row["cursor"], row["state"], message),
        )


def _sync_host(uri, rows):
    """Merge one host’s worker events into local history."""
    try:
        # Keep each SSH request bounded, even with a long queue of abandoned jobs.

        for first in range(0, len(rows), 32):
            group = rows[first : first + 32]
            batches = transport.event_batch(uri, {r["job"]: r["cursor"] for r in group})

            for row in group:
                try:
                    _apply_events(row, batches[row["job"]])
                except (ValueError, TypeError, KeyError, OverflowError, IndexError):
                    _warn(
                        row,
                        "Invalid target journal. Inspect the guest before retrying.",
                        "unconfirmed",
                    )

        return True
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        OverflowError,
        subprocess.SubprocessError,
    ):

        for row in rows:
            _warn(row, "Unable to poll target; reconnecting", row["state"])

        return False


class JournalPoller:
    """One outstanding batch per endpoint. Slow hosts never hold up the desktop."""

    def __init__(self):
        """Initialize background journal synchronization."""
        self.lock = threading.Lock()
        self.pending = set()
        self.retries = {}
        self.next_check = {}

    def retry(self):
        """Schedule another attempt after a failed read."""
        with self.lock:
            self.retries.clear()
            self.next_check.clear()

    def schedule(self, uri, rows):
        """Queue the next synchronization pass."""
        with self.lock:
            delay, due = self.retries.get(uri, (0, 0))
            if uri in self.pending or due > time.monotonic():
                return
            now = time.monotonic()
            self.next_check = {key: t for key, t in self.next_check.items() if t > now}
            rows = [
                r
                for r in rows
                if r["state"] != "unconfirmed" or r["job"] not in self.next_check
            ]
            if not rows:
                return
            self.pending.add(uri)

        def work():
            """Read pending host events in the background."""
            success = False
            try:
                success = _sync_host(uri, rows)
            finally:
                with self.lock:
                    self.pending.discard(uri)
                    if success:
                        self.retries.pop(uri, None)

                        for row in rows:
                            if (
                                row["state"] == "unconfirmed"
                                and time.time() - row["started"] > 120
                            ):
                                self.next_check[row["job"]] = time.monotonic() + 120

                    else:
                        pause = min(120, max(6, delay * 2))
                        self.retries[uri] = pause, time.monotonic() + pause

        if not background.journals.submit(work):
            with self.lock:
                self.pending.discard(uri)


def sync(poller=None, *, endpoints=None):
    """Reconcile detached worker state with local tasks."""
    with db() as c:
        rows = c.execute("""select id,started,state,latest,uri,job,cursor from tasks
                            where job is not null and state in ('running','unconfirmed')""").fetchall()
    groups = {}

    for row in rows:
        if endpoints is None or row["uri"] in endpoints:
            groups.setdefault(row["uri"], []).append(row)

    for uri, jobs in groups.items():
        if poller is None:
            _sync_host(uri, jobs)
        else:
            poller.schedule(uri, jobs)
