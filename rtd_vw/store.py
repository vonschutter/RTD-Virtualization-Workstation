"""Persist host settings and task history so detached jobs survive UI restarts."""

import json
import os
import re
import sqlite3
import subprocess
import time
from contextlib import closing, contextmanager
from pathlib import Path

from . import transport

ROOT = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "rtd-vw"
SCRIPTS = ROOT / "scripts"
PROFILES = ROOT / "profiles"


@contextmanager
def db():
    for path in (ROOT, SCRIPTS):
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    with closing(sqlite3.connect(ROOT / "history.db", timeout=10)) as c, c:
        c.row_factory = sqlite3.Row
        c.executescript("""create table if not exists prefs(k text primary key,v text);
        create table if not exists tasks(id integer primary key,started real,updated real,host text,label text,state text,detail text,job text,uri text);
        create table if not exists deployments(task integer primary key,vm_uuid text not null);
        create table if not exists hosts(name text primary key,uri text);
        insert or ignore into hosts values('local','qemu:///system');""")
        yield c


def get(key, default=None):
    with db() as c:
        row = c.execute("select v from prefs where k=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default


def put(key, value):
    with db() as c:
        c.execute("insert or replace into prefs values(?,?)", (key, json.dumps(value)))


def local_paths():
    return dict(
        definitions=str(PROFILES), iso=str(Path.home() / "Virtual-DVDs" / "Downloaded")
    ) | get("local-paths", {})


def profiles():
    return Path(local_paths()["definitions"])


def hosts():
    with db() as c:
        return dict(c.execute("select * from hosts"))


def host_labels():
    with db() as c:
        return {
            key.removeprefix("host-label:"): json.loads(value)
            for key, value in c.execute(
                "select k,v from prefs where k glob 'host-label:*'"
            )
        }


def add(name, uri):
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
        if display_name is not None:
            c.execute(
                "insert or replace into prefs values(?,?)",
                ("host-label:" + host, json.dumps(display_name)),
            )
        if offline is None:
            return
        c.execute(
            "insert or replace into prefs values('offline',?)",
            (json.dumps(sorted(offline)),),
        )


def start(host, label, job=None, *, vm_uuid=None):
    now = time.time()
    uri = hosts()[host]
    with db() as c:
        task = c.execute(
            "insert into tasks(started,updated,host,label,state,detail,job,uri) values(?,?,?,?,?,?,?,?)",
            (now, now, host, label, "running", "Starting", job, uri),
        ).lastrowid
        if vm_uuid:
            c.execute("insert into deployments values(?,?)", (task, vm_uuid))
        return task


def finish(i, state, detail, updated=None):
    with db() as c:
        c.execute(
            "update tasks set updated=?,state=?,detail=? where id=?",
            (updated or time.time(), state, detail, i),
        )


def tasks(i=None):
    with db() as c:
        query = "select tasks.*, deployments.vm_uuid from tasks left join deployments on tasks.id=deployments.task"
        rows = c.execute(
            query + (" order by id desc limit 200" if i is None else " where id=?"),
            () if i is None else (i,),
        )
        return [dict(row) for row in rows]


def sync():
    with db() as c:
        rows = c.execute(
            "select * from tasks where job is not null and state in ('running','unconfirmed')"
        ).fetchall()
    for row in rows:
        try:
            lines = transport.events(row["uri"], row["job"])
        except (OSError, ValueError, subprocess.SubprocessError):
            if not row["detail"].endswith("Unable to poll target; reconnecting"):
                finish(
                    row["id"],
                    row["state"],
                    row["detail"] + "\nUnable to poll target; reconnecting",
                )
            continue
        if lines:
            finish(
                row["id"],
                lines[-1][1],
                "\n".join(
                    time.strftime("%H:%M:%S", time.localtime(t)) + "  " + msg
                    for t, state, msg in lines
                ),
                updated=lines[-1][0],
            )
