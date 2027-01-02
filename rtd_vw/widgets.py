#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  widgets.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Share accessible controls so desktop dialogs behave consistently.
#:: Value:        Keep labels, controls and confirmations consistent.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Share accessible controls so desktop dialogs behave consistently."""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk as Gdk
from gi.repository import GLib as GLib
from gi.repository import Gtk


def fit_window(window, width, height):
    """Keep initial sizes within the monitor work area, including window borders."""
    display = window.get_display()
    parent = window.get_transient_for()
    monitor = (
        display.get_monitor_at_window(parent.get_window())
        if parent and parent.get_window()
        else display.get_primary_monitor() or display.get_monitor(0)
    )
    if monitor:
        area = monitor.get_workarea()
        if area.width > 32 and area.height > 64:
            width = min(width, area.width - 32)
            height = min(height, area.height - 64)
    window.set_default_size(width, height)


def table_density(tree, classic, normal):
    """GTK 3 cell padding is a renderer property, not a CSS property."""

    for column in tree.get_columns():

        for cell in column.get_cells():
            if isinstance(cell, Gtk.CellRendererText):
                cell.props.ypad = 2 if classic else normal

        column.queue_resize()


def box(vertical=False, space=8, margin=0):
    """Create a container with standard spacing."""
    return Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL
        if vertical
        else Gtk.Orientation.HORIZONTAL,
        spacing=space,
        margin=margin,
    )


def pack(parent, *items):
    """Add a child with the requested expansion policy."""

    for w in items:
        parent.pack_start(w, False, False, 0)

    return parent


def label(text="", style=None):
    """Create a consistently aligned text label."""
    w = Gtk.Label(label=text, xalign=0, selectable=False)
    if style:
        w.get_style_context().add_class(style)
    return w


def button(text, fn, icon=None, style=None):
    """Connect a button to its action."""
    w = Gtk.Button(label=text) if text else Gtk.Button()
    if icon:
        w.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        w.set_always_show_image(True)
    if style:
        w.get_style_context().add_class(style)
    w.connect("clicked", lambda *_: fn())
    return w


def combo(items, value=None):
    """Build a selector from the supplied choices."""
    w = Gtk.ComboBoxText()

    for item in items:
        w.append(item, item)

    if items:
        w.set_active(0)
    if value is not None:
        w.set_active_id(value)
    return w


def scroll(w):
    """Wrap a widget in a scrollable container."""
    s = Gtk.ScrolledWindow()
    s.add(w)
    return s


def editor(text="", editable=True):
    """Create a text editor with the supplied content."""
    w = Gtk.TextView(
        monospace=True,
        editable=editable,
        left_margin=12,
        right_margin=12,
        top_margin=12,
        bottom_margin=12,
    )
    w.get_buffer().set_text(text)
    return w


def content(w):
    """Prepare the main dialog content area."""
    b = w.get_buffer()
    return b.get_text(*b.get_bounds(), True)


def message(parent, text, confirm=False):
    """Present a message to the desktop user."""
    d = Gtk.MessageDialog(
        transient_for=parent,
        modal=True,
        message_type=Gtk.MessageType.WARNING if confirm else Gtk.MessageType.INFO,
        buttons=Gtk.ButtonsType.OK_CANCEL if confirm else Gtk.ButtonsType.OK,
        text=str(text)[:2500],
    )
    result = d.run()
    d.destroy()
    return result == Gtk.ResponseType.OK


def choose(parent, title, save=False):
    """Request a selection from the available options."""
    d = Gtk.FileChooserNative.new(
        title,
        parent,
        Gtk.FileChooserAction.SAVE if save else Gtk.FileChooserAction.OPEN,
        None,
        None,
    )
    d.set_do_overwrite_confirmation(True)
    path = d.get_filename() if d.run() == Gtk.ResponseType.ACCEPT else None
    d.destroy()
    return path


def form(parent, title, fields, accept="Apply", *, required_choice=None):
    """Build a dialog for related fields."""
    d = Gtk.Dialog(title=title, transient_for=parent, modal=True)
    d.add_button("Cancel", 0)
    d.add_button(accept, 1).get_style_context().add_class("suggested-action")
    g = Gtk.Grid(column_spacing=16, row_spacing=10, margin=20)
    widgets = []

    for i, (name, initial) in enumerate(fields):
        g.attach(label(name), 0, i, 1, 1)
        if isinstance(initial, list):
            w = combo(initial)
        elif isinstance(initial, bool):
            w = Gtk.CheckButton(active=initial)
        else:
            w = Gtk.Entry(
                text=initial or "", visibility=initial is not None, width_chars=36
            )
        w.get_accessible().set_name(name)
        g.attach(w, 1, i, 1, 1)
        widgets.append(w)

    if required_choice is not None:
        choice = widgets[required_choice]
        d.set_response_sensitive(1, False)
        choice.connect(
            "changed", lambda w: d.set_response_sensitive(1, w.get_active() > 0)
        )
    d.get_content_area().pack_start(scroll(g), True, True, 0)
    d.set_default_size(565, min(410, 100 + len(fields) * 52))
    d.show_all()
    result = None
    if d.run() == 1:
        result = [read(w) for w in widgets]
    d.destroy()
    return result


def read(w):
    """Read the current form values."""
    if isinstance(w, Gtk.ComboBoxText):
        return w.get_active_text()
    if isinstance(w, Gtk.CheckButton):
        return w.get_active()
    if isinstance(w, Gtk.SpinButton):
        return w.get_value_as_int()
    return w.get_text()


def document(parent, title, text, edit=False):
    """Display a text document."""
    d = Gtk.Dialog(title=title, transient_for=parent, modal=True)
    d.set_default_size(760, 560)
    d.add_button("Cancel" if edit else "Close", 0)
    if edit:
        d.add_button("Apply", 1)
    view = editor(text, edit)
    if not edit:
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
    d.get_content_area().pack_start(scroll(view), True, True, 0)
    d.show_all()
    result = content(view) if d.run() == 1 else None
    d.destroy()
    return result


def describe(widget, text):
    """Format details for the visible description."""
    widget.get_accessible().set_name(text)
    widget.set_tooltip_text(text)
    return widget


def icon_button(icon, title, action):
    """Build an accessible icon action."""
    return describe(button("", action, icon, "flat"), title)


def menu_button(title, icon, items):
    """Create a button that opens a menu."""
    menu = Gtk.Menu()

    for item in items:
        if item is None:
            menu.append(Gtk.SeparatorMenuItem())
            continue
        name, fn = item
        entry = Gtk.MenuItem(label=name)
        entry.connect("activate", lambda _, fn=fn: fn())
        menu.append(entry)

    menu.show_all()
    w = Gtk.MenuButton()
    w.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
    w.set_popup(menu)
    return describe(w, title)


def card(*children):
    """Group related widgets in a card."""
    w = pack(box(True, 10), *children)
    w.get_style_context().add_class("card")
    return w


def detail(text):
    """Display a labeled detail."""
    w = label(text, "muted")
    w.set_line_wrap(True)
    w.set_max_width_chars(65)
    return w


def spread(left, *right):
    """Arrange controls across the available width."""
    row = box()
    row.pack_start(left, True, True, 0)
    return pack(row, *right)


def confirm(parent, title, body, verb, destructive=True):
    """Ask for confirmation before proceeding."""
    dialog = Gtk.MessageDialog(
        transient_for=parent,
        modal=True,
        message_type=Gtk.MessageType.WARNING
        if destructive
        else Gtk.MessageType.QUESTION,
        text=title,
    )
    dialog.format_secondary_text(body)
    dialog.add_button("Cancel", 0)
    dialog.add_button(verb, 1).get_style_context().add_class(
        "destructive-action" if destructive else "suggested-action"
    )
    dialog.set_default_response(0)
    try:
        return dialog.run() == 1
    finally:
        dialog.destroy()
