#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  legacy.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Read RTD build defaults as data only; never execute shell or copy secrets to
#::               profiles.
#:: Value:        Migrate earlier setup choices without executing user configuration.
#:: Usage:        Use through the installed rtd-vw command as a regular user.
#:: Examples:     rtd-vw profile validate examples/ubuntu-dev.yaml
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Read RTD build defaults as data only; never execute shell or copy secrets to profiles."""

import base64
import os
import re
import stat
from pathlib import Path
from zoneinfo import ZoneInfo

from . import profile

REFERENCE = "rtd://build-defaults"
LABEL = "RTD defaults"


def read_user_file(path, *, defaults=False):
    """Read only regular files owned and protected by the current account."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o022
            ):
                return ""
            data = stream.read(65537)
            text = data.decode() if len(data) <= 65536 else ""
            # Check permissions on the same descriptor we read. Public keys may
            # be shared, but never import a group/world-readable guest secret.
            if defaults and info.st_mode & 0o077:
                text = "\n".join(
                    line
                    for line in text.splitlines()
                    if not line.startswith("Preference_InitialUserPassword=")
                )
            return text
    except (OSError, ValueError):
        return ""


def preferences():
    """Import supported RTD values without evaluating shell code."""
    root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    path = Path(
        os.environ.get("_OEM_USER_VM_PREFERENCES") or root / "rtd/build_defaults.inf"
    )
    fields = {
        "InitialUser": "_OEM_USER",
        "InitialUserFullName": "_OEM_USER_FULLNAME",
        "InitialUserGroup": "_OEM_USER_GROUP",
        "InitialUserPassword": "_OEM_USER_PASSWORD",
        "InitialKeyboardLayout": "_OEM_USER_KEYBOARD_LAYOUT",
        "InitialLanguage": "_OEM_USER_LANGUAGE",
        "InitialLanguageEncoding": "_OEM_USER_LANGUAGE_ENCODING",
        "InitialTimeZone": "_OEM_USER_TIMEZONE",
        "CopySSHKey": "_OEM_COPY_SSH_KEY",
    }
    result = {
        field: os.environ[name]
        for field, name in fields.items()
        if os.environ.get(name)
    }

    for line in read_user_file(path, defaults=True).splitlines():
        key, sep, value = line.partition("=")
        if (
            sep
            and key.startswith("Preference_")
            and key.removeprefix("Preference_") in fields
        ):
            result[key.removeprefix("Preference_")] = value

    return result


class CryptHash(str):
    """Distinguish a saved Linux crypt value from a new plaintext password."""


def password():
    """Resolve the legacy password only when needed."""
    value = preferences().get("InitialUserPassword", "")
    if not value or value.startswith("*") or value.startswith("!"):
        raise ValueError(
            "No private RTD password available. Check defaults file permissions (0600) or choose Set Password."
        )
    if value.startswith("$"):
        if not re.fullmatch(r"\$(?:[56]|y)\$[./a-zA-Z0-9=$]{8,240}", value):
            raise ValueError("Unsupported RTD password hash. Choose Set Password.")
        return CryptHash(value)
    return value


def public_keys():
    """Only inspect public files; prefer the user's standard Ed25519 identity."""
    folder = Path.home() / ".ssh"
    keys = {}
    if folder.is_symlink():
        return []

    for path in sorted(
        folder.glob("*.pub"),
        key=lambda f: (f.name != "id_ed25519.pub", f.name != "id_rsa.pub", f.name),
    ):

        for line in read_user_file(path).splitlines():
            fields = line.split()
            if len(fields) < 2:
                continue
            kind, encoded = fields[:2]
            try:
                blob = base64.b64decode(encoded, validate=True)
                name = kind.encode()
                if (
                    not blob.startswith(len(name).to_bytes(4, "big") + name)
                    or len(blob) < len(name) + 36
                ):
                    continue
                key = kind + " " + encoded
                profile.Profile(schema_version=1, name="check", ssh_keys=[key])
            except (ValueError, OverflowError):
                continue
            keys.setdefault(blob, key)

    return list(keys.values())


def account(base):
    """Read compatible account defaults."""
    data = preferences()
    values = dict(base)

    for field, key in [
        ("username", "InitialUser"),
        ("full_name", "InitialUserFullName"),
        ("user_group", "InitialUserGroup"),
        ("keyboard", "InitialKeyboardLayout"),
    ]:
        value = data.get(key)
        if value:
            try:
                profile.Profile(schema_version=1, name="check", **{field: value})
            except ValueError:
                continue
            values[field] = value

    # Some older RTD forms shifted the zone into the encoding column.

    for key in ("InitialTimeZone", "InitialLanguageEncoding"):
        zone = data.get(key, "")
        if not zone:
            continue
        try:
            ZoneInfo(zone)
        except (ValueError, KeyError):
            continue
        values["timezone"] = zone
        break

    language = data.get("InitialLanguage", "")
    if re.fullmatch(r"[a-z]{2,3}(_[A-Z]{2})?(\.[A-Za-z0-9-]+)?", language):
        encoding = data.get("InitialLanguageEncoding", "")
        if (
            not re.fullmatch(r"[A-Za-z0-9-]{2,16}", encoding)
            or encoding.upper() == "UTF8"
        ):
            encoding = "UTF-8"
        values["locale"] = language if "." in language else language + "." + encoding
    if data.get("InitialUserPassword"):
        values["password_ref"] = REFERENCE
    if data.get("CopySSHKey", "YES").upper() not in ("NO", "FALSE", "0"):
        values["ssh_keys"] = public_keys()[:1]
    return values


def credential_label(ref):
    """Format a credential reference for display."""
    return LABEL if ref == REFERENCE else ref.removeprefix("keyring://rtd/")


def credential_ref(name):
    """Return the indirect reference rather than the password."""
    return REFERENCE if name == LABEL else "keyring://rtd/" + name
