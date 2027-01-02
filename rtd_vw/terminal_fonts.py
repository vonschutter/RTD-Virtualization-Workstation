#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  terminal_fonts.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Choose a local VTE font for RTD shell prompts without changing the GTK theme.
#:: Value:        Keep shell glyphs readable without changing global font settings.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Choose a local VTE font for RTD shell prompts without changing the GTK theme."""

from weakref import WeakSet

import gi

gi.require_version("Pango", "1.0")
from gi.repository import Pango

from . import store
from .widgets import Gtk, detail, label, pack, spread

# RTD-Setup uses SauceCodePro in Konsole and GNOME Terminal. Check the real
# font, not just its name: unpatched fonts often lack the Powerline separators.
PREFERRED = ("SauceCodePro", "JetBrainsMono", "CaskaydiaMono", "Hack", "FiraCode")
GLYPHS = "\ue0b6\ue0b0\ue0b4\uf120\uf07c"
_terminals = WeakSet()


def candidates(context):
    """List the available terminal font candidates."""
    names = {
        f.get_name()
        for f in context.list_families()
        if f.is_monospace()
        and ("Nerd Font" in f.get_name() or f.get_name().endswith(" NF"))
        and not f.get_name().startswith("Symbols ")
    }
    preferred = [
        family + suffix
        for family in PREFERRED
        for suffix in (" Nerd Font Mono", " Nerd Font", " NF")
    ]
    return [name for name in preferred if name in names] + sorted(
        names.difference(preferred)
    )


def resolve(context, choice, base):
    """Preserve the desktop's terminal size and fall back to VTE's own default."""
    if choice == "system":
        return base
    names = candidates(context)
    if choice in names:
        desc = base.copy()
        desc.set_family(choice)
        return desc

    for name in names:
        desc = base.copy()
        desc.set_family(name)
        font = context.load_font(desc)
        if font and all(font.has_char(char) for char in GLYPHS):
            return desc

    return base


def apply(term, choice):
    """Apply the selected font to a terminal."""
    term.set_font(resolve(term.get_pango_context(), choice, term.rtd_base_font))


def configure(term):
    """Configure the terminal’s display font."""
    term.rtd_base_font = term.get_font().copy()
    _terminals.add(term)
    term.connect("destroy", _terminals.discard)
    apply(term, store.get("terminal-font", "auto"))


def apply_to_open(choice):
    """Refresh fonts in existing terminal views."""

    for term in list(_terminals):
        apply(term, choice)


def settings(area):
    """Preview a prompt without running a shell or altering an active session."""
    context = area.get_pango_context()
    base = Pango.FontDescription.from_string("Monospace 11")
    automatic = resolve(context, "auto", base).get_family()
    selector = Gtk.ComboBoxText()
    selector.get_accessible().set_name("Terminal font")
    selector.append("auto", "Automatic · " + automatic)
    selector.append("system", "System monospace")

    for name in candidates(context):
        selector.append(name, name)

    sample = label("   alex@server    ~  15:38 ")

    def preview(*_):
        """Render a sample with the requested font."""
        desc = resolve(context, selector.get_active_id(), base)
        attrs = Pango.AttrList()
        attrs.insert(Pango.attr_font_desc_new(desc))
        sample.set_attributes(attrs)

    selector.connect("changed", preview)
    if not selector.set_active_id(store.get("terminal-font", "auto")):
        selector.set_active_id("auto")
    pack(
        area,
        spread(label("Terminal font"), selector),
        sample,
        detail(
            "SSH and serial terminals use fonts on this workstation. Automatic prefers an installed monospace Nerd Font. Save to apply to open terminals."
            if automatic != base.get_family()
            else "No compatible Nerd Font found. Install a monospace Nerd Font on this workstation and restart Workstation to use it."
        ),
    )
    return selector
