"""Interactive SSH workspaces. Only OpenSSH handles passwords and key prompts."""

import os

from . import console, defaults, services, store, transport
from .widgets import Gdk, Gtk, button, detail, label, pack, spread


def preference_key(uri, uid):
    return f"guest-ssh:{uri}/{uid}"


class GuestLogin(Gtk.Dialog):
    """Offer manual login immediately, even when address discovery is slow."""

    def __init__(self, owner, pair, name):
        host, self.uid = pair
        self.uri = owner.hosts[host]
        title = f"SSH Terminal · {name}"
        super().__init__(
            title=title, transient_for=owner, modal=True, destroy_with_parent=True
        )
        self.closed = False
        self.connect("destroy", self._closed)
        self.add_button("Cancel", Gtk.ResponseType.CANCEL)
        accept = self.add_button("Connect", Gtk.ResponseType.OK)
        accept.get_style_context().add_class("suggested-action")
        self.set_default_response(Gtk.ResponseType.OK)
        saved = store.get(preference_key(self.uri, self.uid), {})
        area = self.get_content_area()
        area.set_border_width(18)
        area.set_spacing(12)
        grid = Gtk.Grid(column_spacing=16, row_spacing=10)
        self.addresses = Gtk.ComboBoxText.new_with_entry()
        self.addresses.set_hexpand(True)
        self.address = self.addresses.get_child()
        self.address.set_placeholder_text("Guest IP, hostname or SSH alias")
        self.address.set_text(saved.get("host", ""))
        self.user = Gtk.Entry(
            text=saved["user"]
            if "user" in saved
            else defaults.settings()["account"]["username"]
        )
        self.user.set_placeholder_text("SSH default")
        self.port = Gtk.Entry(
            text=saved.get("port", ""), placeholder_text="SSH default (usually 22)"
        )
        for i, (caption, field, entry) in enumerate(
            (
                ("Guest address", self.addresses, self.address),
                ("Guest username", self.user, self.user),
                ("SSH port", self.port, self.port),
            )
        ):
            grid.attach(label(caption), 0, i, 1, 1)
            grid.attach(field, 1, i, 1, 1)
            entry.set_width_chars(32)
            entry.set_activates_default(True)
            entry.get_accessible().set_name(caption)
        self.hint = detail("Looking up guest addresses… You can also type one now.")
        pack(
            area,
            detail(f"Guest: {name}  ·  Host: {owner.host_label(host)}"),
            grid,
            self.hint,
        )
        self.jump = Gtk.CheckButton(
            label="Connect through " + owner.host_label(host) + " (SSH jump host)"
        )
        if transport.address(self.uri):
            self.jump.set_active(saved.get("jump", True))
            pack(
                area,
                self.jump,
                detail(
                    "Use this for private VM networks. Clear it to connect directly from this workstation."
                ),
            )
        self.primary = Gtk.CheckButton(
            label="Use SSH as the main connection for this VM"
        )
        self.primary.set_active(saved.get("primary", False))
        self.error = detail("")
        self.error.get_style_context().add_class("warning")
        pack(
            area,
            self.primary,
            detail(
                "Connection settings are remembered. Verify the guest fingerprint and enter any password in the terminal."
            ),
            self.error,
        )
        self.show_all()
        self.error.hide()
        self.address.grab_focus()
        uri, uid = self.uri, self.uid
        owner.async_call(
            lambda: services.guest_addresses(uri, name, uid),
            self.suggest,
            lambda _: self.suggest([]),
        )

    def _closed(self, *_):
        self.closed = True

    def suggest(self, addresses):
        if self.closed:
            return
        for address in addresses:
            self.addresses.append_text(address)
        if not addresses:
            self.hint.set_text(
                "No address found. Enter the guest hostname or check its IP with “ip addr” in the console."
            )
        elif not self.address.get_text():
            self.addresses.set_active(0)
            self.hint.set_text("Check the suggested address or type another one.")
        elif self.address.get_text() not in addresses:
            self.hint.set_text(
                "The entered address differs from the detected addresses. Check the list before connecting."
            )
        else:
            self.hint.set_text("Guest address detected.")

    def choose(self):
        try:
            while self.run() == Gtk.ResponseType.OK:
                options = {
                    "host": self.address.get_text().strip(),
                    "user": self.user.get_text().strip(),
                    "port": self.port.get_text().strip(),
                    "jump": self.jump.get_active(),
                }
                try:
                    transport.guest_ssh(self.uri, self.uid, **options)
                except ValueError as exc:
                    self.error.set_text(str(exc))
                    self.error.show()
                    continue
                return options | {"primary": self.primary.get_active()}
        finally:
            self.destroy()


class SSHWorkspace(Gtk.Box):
    """Keep the same PTY when its host or VM view is hidden and shown again."""

    def __init__(self, argv):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.argv = argv
        self.screen = Gtk.ScrolledWindow()
        self.screen.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.pack_start(self.screen, True, True, 0)
        self.status = detail("Connecting…")
        self.retry = button("Reconnect", self.start)
        self.bar = spread(self.status, self.retry, button("Close SSH", self.destroy))
        self.bar.set_border_width(5)
        pack(self, self.bar)
        self.term = None
        self.start()

    def start(self):
        if self.term is not None:
            self.term.destroy()
        self.status.set_text("Connecting…")
        self.retry.set_sensitive(False)
        term = self.term = console.terminal(argv=self.argv, started=self.started)
        term.set_scrollback_lines(10000)
        term.connect("key-press-event", self.shortcut)
        term.connect("child-exited", self.exited)
        term.connect("destroy", self.clear)
        term.connect("map", lambda widget: widget.grab_focus())
        self.screen.add(term)
        term.show()

    def clear(self, term):
        if self.term is term:
            self.term = None

    def started(self, term, pid, error, *_):
        if term is self.term and term is not None and not self.retry.get_sensitive():
            if error:
                self.status.set_text(str(error))
                self.retry.set_sensitive(True)
            else:
                self.status.set_text(
                    "SSH  ·  Ctrl+Shift+C to copy  ·  Ctrl+Shift+V to paste"
                )

    def exited(self, term, status):
        if term is self.term:
            code = os.waitstatus_to_exitcode(status)
            self.status.set_text(
                "Session ended"
                if not code
                else f"SSH exited ({code}). Check the terminal output before reconnecting."
            )
            self.retry.set_sensitive(True)

    def shortcut(self, term, event):
        modifiers = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK
        if event.state & modifiers == modifiers:
            key = Gdk.keyval_to_lower(event.keyval)
            if key == Gdk.KEY_c:
                term.copy_clipboard_format(console.Vte.Format.TEXT)
                return True
            if key == Gdk.KEY_v:
                term.paste_clipboard()
                return True
        return False
