#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  inventory.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Desktop-only libvirt connection lifetime, event invalidation and reconciliation.
#:: Value:        Release stale connections when an inventory changes.
#:: Usage:        Use through the installed rtd-vw command as a regular user.
#:: Examples:     rtd-vw host list
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Desktop-only libvirt connection lifetime, event invalidation and reconciliation."""

import threading
import time
from contextlib import suppress

import libvirt

from . import services, transport

_events = False


def start_events():
    """Register before opening connections. Polling still works on other drivers."""
    global _events
    if _events:
        return
    # libvirt's default backend can iterate GLib's *shared* context. Running
    # that backend on another thread races GTK and SPICE coroutine callbacks.
    try:
        import gi

        gi.require_version("LibvirtGLib", "1.0")
        from gi.repository import LibvirtGLib

        LibvirtGLib.init(None)
        LibvirtGLib.event_register()
    except (ImportError, ValueError, libvirt.libvirtError):
        return
    _events = True


class HostSession:
    """One reader per host. Call read and close off the main loop."""

    def __init__(self, uri):
        """Initialize the per-host connection and event state."""
        self.uri = uri
        self.lock = threading.Lock()
        self.closed = False
        self.connection = self.handler = self.topology = None
        self.definitions = {}
        self.dirty = threading.Event()
        self.changes_lock = threading.Lock()
        self.changed_ids = set()
        self.due = self.reconcile = self.failures = 0

    def changed(self, connection=None, domain=None, *_):
        """Invalidate cached inventory after a libvirt event."""
        # UUIDString uses the handle's local identity; never fetch XML in the callback.
        uid = domain.UUIDString() if domain is not None else None
        with self.changes_lock:
            self.changed_ids.add(uid)
            self.dirty.set()

    def ready(self):
        """Check whether the host connection is reusable."""
        return self.dirty.is_set() or time.monotonic() >= self.due

    def read(self, force=False, foreground=False):
        """Read the guest inventory from the active connection."""
        with self.lock:
            if self.closed:
                raise RuntimeError("Host disconnected")
            try:
                if self.connection is None:
                    self.connection = transport.connect(self.uri)
                    if _events:
                        with suppress(libvirt.libvirtError):
                            self.handler = self.connection.domainEventRegisterAny(
                                None,
                                libvirt.VIR_DOMAIN_EVENT_ID_LIFECYCLE,
                                self.changed,
                                None,
                            )
                with self.changes_lock:
                    changed, self.changed_ids = self.changed_ids, set()
                    self.dirty.clear()
                if force or None in changed or time.monotonic() >= self.reconcile:
                    self.topology = services.topology(self.connection)
                    self.definitions.clear()
                    self.reconcile = time.monotonic() + 60
                elif changed:
                    self.definitions = {
                        key: value
                        for key, value in self.definitions.items()
                        if key[0] not in changed
                    }
                result = services.sample(
                    self.connection, self.topology, self.definitions
                )
                self.failures = 0
                self.due = time.monotonic() + (4 if foreground else 10)
                return result
            except Exception:
                self._release()
                self.failures = min(self.failures + 1, 5)
                self.due = time.monotonic() + min(120, 4 * 2**self.failures)
                raise

    def _release(self):
        """Release event hooks and the connection handle."""
        if self.connection:
            if self.handler is not None:
                with suppress(libvirt.libvirtError):
                    self.connection.domainEventDeregisterAny(self.handler)
            with suppress(libvirt.libvirtError):
                self.connection.close()
        self.connection = self.handler = self.topology = None
        self.definitions.clear()
        self.dirty.clear()
        self.reconcile = 0

    def close(self):
        """Stop tracking this host."""
        with self.lock:
            self.closed = True
            self._release()
