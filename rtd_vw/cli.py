#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  cli.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Expose workstation services to scripts without duplicating deployment logic.
#:: Value:        Use the same validation and host services as the desktop.
#:: Usage:        Use through the installed rtd-vw command as a regular user.
#:: Examples:     rtd-vw host list
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Expose workstation services to scripts without duplicating deployment logic."""

import argparse
from dataclasses import asdict
import json
import sys

import libvirt
import yaml

from . import presets, processors, profile, services, store, transport


def parser():
    """Build the command hierarchy and per-operation arguments."""
    root = argparse.ArgumentParser(
        prog="rtd-vw",
        description="KVM workstation · add --json anywhere for structured results",
    )
    root.add_argument("--json", action="store_true")
    commands = root.add_subparsers(dest="group", required=True)

    for group, ops in {
        "host": ["list", "add", "test", "cpu"],
        "vm": [
            "list",
            *services.POWER,
            "snapshot",
            "restore",
            "delete-snapshot",
            "clone",
            "snapshots",
            "compatibility",
        ],
        "iso": ["download", "list"],
        "profile": ["validate", "show", "presets"],
        "task": ["list", "logs", "cancel"],
    }.items():
        sub = commands.add_parser(group).add_subparsers(dest="op", required=True)

        for op in ops:
            cmd = sub.add_parser(op)
            if group in ("vm", "iso") or op in ("test", "cpu"):
                cmd.add_argument("--host", default="local")
            if (
                group == "vm"
                and op != "list"
                or (group == "profile" and op != "presets")
                or op == "download"
                or op in ("logs", "add", "cancel")
            ):
                cmd.add_argument("target")
            if op == "compatibility":
                cmd.add_argument(
                    "--destination",
                    help="Saved host alias to compare without migrating",
                )
            if op == "add":
                cmd.add_argument("uri")
            if op == "download":
                cmd.add_argument("--version", required=True)
            if op in ("snapshot", "restore", "delete-snapshot", "clone"):
                cmd.add_argument("--name", required=True)
            if op == "clone":
                cmd.add_argument(
                    "--tshirt-size",
                    type=str.upper,
                    choices=profile.SIZES,
                    help="Use a configured size without shrinking the clone disk",
                )
                identity = cmd.add_mutually_exclusive_group(required=True)
                identity.add_argument(
                    "--keep-identity",
                    action="store_true",
                    help="Explicitly retain source machine identity and credentials",
                )
                identity.add_argument("--sysprep", action="store_true")
                identity.add_argument("--guest-identity", action="store_true")
            if op in ("restore", "delete-snapshot", "off", "reset", "undefine"):
                cmd.add_argument("--yes", required=True, action="store_true")

    deploy = commands.add_parser("deploy")
    deploy.add_argument("--profile", required=True)
    deploy.add_argument(
        "--scripts-only",
        action="store_true",
        help="Run the profile scripts again on the existing VM",
    )
    deploy.add_argument("--trust-scripts", action="store_true")
    deploy.add_argument(
        "--accept-license",
        action="store_true",
        help="Accept the guest OS license for this installation only",
    )
    deploy.add_argument(
        "--windows-index",
        type=int,
        help="Windows edition index in install.wim or install.esd",
    )
    deploy.add_argument(
        "--virtio-iso", help="Trusted virtio-win ISO path on the target host"
    )
    deploy.add_argument(
        "--windows-key-stdin",
        action="store_true",
        help="Read a Windows setup key from standard input, not the command line",
    )
    return root


def dispatch(a):
    """Route parsed options to the shared workstation service."""
    # Inspecting a profile should not open or migrate the user's task database.
    if a.group == "profile":
        if a.op == "presets":
            return {key: asdict(recipe) for key, recipe in presets.CATALOG.items()}
        p = profile.load(a.target)
        return p.model_dump() if a.op == "show" else {"valid": True}
    hosts = store.hosts()
    if a.group == "host":
        if a.op == "add":
            store.add(a.target, a.uri)
        elif a.op == "test":
            return services.inventory(hosts[a.host])
        elif a.op == "cpu":
            cpu = processors.inspect_host(hosts[a.host])
            return dict(processor=cpu, report=processors.report(cpu))
        return store.hosts()
    if a.group == "deploy":
        p = profile.load(a.profile)
        if not a.scripts_only and p.distribution == "windows" and p.version == "11":
            note, warn = processors.windows_check(
                processors.inspect_host(hosts[p.host]), processors.profile_info(p)
            )
            if warn:
                print(note, file=sys.stderr)
        return services.submit(
            p,
            a.trust_scripts,
            rerun=a.scripts_only,
            accept_license=a.accept_license,
            windows_index=a.windows_index,
            virtio_iso=a.virtio_iso,
            windows_key=sys.stdin.readline().strip() if a.windows_key_stdin else "",
        )
    if a.group == "iso":
        if a.op == "list":
            return transport.media(hosts[a.host])
        p = profile.Profile(
            schema_version=1,
            name="media",
            host=a.host,
            distribution=a.target,
            version=a.version,
            password_ref="keyring://rtd/unused",
        )
        return services.submit(p, download=True)
    if a.group == "task":
        if a.op == "cancel":
            return services.cancel_task(int(a.target))
        store.sync()
        data = store.tasks(int(a.target) if a.op == "logs" else None)
        if a.op == "logs" and not data:
            raise ValueError("Unknown task")
        return data
    if a.op == "list":
        return services.inventory(hosts[a.host])["vms"]
    if a.op == "compatibility":
        dest = hosts[a.destination] if a.destination else None
        return dict(
            report=processors.compatibility(hosts[a.host], a.target, destination=dest)
        )
    if a.op == "snapshots":
        return services.details(hosts[a.host], a.target)[1]
    value = (
        (
            a.name,
            "agent" if a.guest_identity else a.sysprep,
            store.get("installation", {})
            .get("sizes", profile.SIZES)
            .get(a.tshirt_size),
        )
        if a.op == "clone"
        else getattr(a, "name", None)
    )
    if a.op == "clone":
        return services.action(
            a.host,
            a.target,
            a.op,
            value,
            warning=lambda msg: print(msg, file=sys.stderr),
        ) or {"completed": a.op}
    result = services.action(a.host, a.target, a.op, value)
    if isinstance(result, dict):
        return result
    return {"completed": a.op}


def main():
    """Select text or JSON output and return the process status."""
    libvirt.registerErrorHandler(lambda *_: None, None)
    args = sys.argv[1:]
    machine = "--json" in args
    if machine:
        args.remove("--json")
    a = parser().parse_args(args)
    try:
        result = dispatch(a)
        if not machine and isinstance(result, dict) and "report" in result:
            print(result["report"])
            return 0
        print(
            json.dumps(result)
            if machine
            else yaml.safe_dump(result, sort_keys=False).rstrip()
        )
    except Exception as exc:
        print(json.dumps({"error": str(exc)}) if machine else str(exc), file=sys.stderr)
        return 2 if isinstance(exc, (ValueError, KeyError)) else 1
    return 0
