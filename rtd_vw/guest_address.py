#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  guest_address.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      One editable guest address picker for SSH and RDP. No inventory-wide polling.
#:: Value:        Limit discovery to the guest the user selected.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""One editable guest address picker for SSH and RDP. No inventory-wide polling."""

from . import services
from .widgets import GLib, Gtk, detail, icon_button


class GuestAddress(Gtk.Box):
    """Retry briefly during guest boot, stopping on success, typing or dismissal."""

    def __init__(self, owner, pair, name, op, saved):
        """Initialize the editable address picker and lookup state."""
        super().__init__(spacing=4)
        self.owner, self.pair, self.name, self.op = owner, pair, name, op
        self.uri = owner.hosts[pair[0]]
        self.combo = Gtk.ComboBoxText.new_with_entry()
        self.entry = self.combo.get_child()
        self.entry.set_width_chars(32)
        self.entry.get_accessible().set_name("Guest address")
        self.entry.set_text(saved)
        self.refresh = icon_button(
            "view-refresh-symbolic", "Refresh guest IP addresses", self.lookup
        )
        self.pack_start(self.combo, True, True, 0)
        self.pack_start(self.refresh, False, False, 0)
        self.hint = detail("Looking up guest addresses… You can also type one now.")
        self.busy = self.closed = self.updating = self.typed = False
        self.timer = None
        self.automatic = None
        self.on_suggestion = None
        self.connect("destroy", self._close)
        self.entry.connect("changed", self._typed)

    def _stop_timer(self):
        """Cancel the pending address refresh."""
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None

    def _close(self, *_):
        """Release the timer when the picker closes."""
        self.closed = True
        self.on_suggestion = None
        self._stop_timer()

    def _typed(self, *_):
        """Retain manual input during address discovery."""
        if not self.updating:
            self.typed = True
            self.automatic = None
            self._stop_timer()
            self.hint.set_text(
                "Use the guest’s address, not the virtualization host’s."
            )

    def lookup(self, retries=3):
        """Request addresses for this guest only."""
        if self.closed or self.busy:
            return
        self._stop_timer()
        if not self.entry.get_text().strip():
            self.typed = False
        self.busy = True
        self.refresh.set_sensitive(False)
        self.hint.set_text("Looking up guest addresses…")
        self.hint.set_tooltip_text(None)
        host, uid = self.pair
        uri, name, op = self.uri, self.name, self.op

        def again():
            """Schedule another address lookup."""
            self.timer = None
            self.lookup(retries - 1)
            return False

        def done(addresses, error=None):
            """Apply completed discovery results to the picker."""
            if self.closed:
                return
            self.busy = False
            self.refresh.set_sensitive(True)
            if self.owner.hosts.get(host) != uri:
                self.hint.set_text("Host changed. Close this window and try again.")
                return
            if error:
                self.hint.set_tooltip_text(error)
                self.hint.set_text(
                    "Lookup failed. Enter the address manually or refresh."
                )
                return
            current = self.entry.get_text().strip()
            if not addresses and not current and not self.typed and retries:
                self.hint.set_text("Waiting for a guest IP… Retrying in 4 seconds.")
                self.timer = GLib.timeout_add_seconds(4, again)
                return
            self._suggest(addresses, current)

        self.owner.async_call(
            lambda: services.guest_addresses(uri, name, uid, op),
            done,
            lambda error: done([], error),
        )

    def _suggest(self, addresses, current):
        """Offer discovered addresses without replacing manual input."""
        # A late result must not replace a saved alias or an address being edited.
        self.updating = True
        try:
            self.combo.remove_all()

            for address in addresses:
                self.combo.append_text(address)

            if (
                addresses
                and not self.typed
                and (not current or current == self.automatic)
            ):
                self.automatic = addresses[0]
                self.combo.set_active(0)
            elif self.entry.get_text().strip() != current:
                self.entry.set_text(current)
        finally:
            self.updating = False
        value = self.entry.get_text().strip()
        if not addresses:
            self.hint.set_text("No IP found. Type an address or refresh after startup.")
        elif value not in addresses:
            self.hint.set_text(
                f"Address differs from {addresses[0]}. Choose from the list or keep your entry."
            )
        else:
            self.hint.set_text(
                "Verify the suggested IP. Cached addresses can be stale."
            )
        if self.on_suggestion:
            self.on_suggestion(addresses)
