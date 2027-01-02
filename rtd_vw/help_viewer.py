#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  help_viewer.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Read the bundled Markdown handbook offline without a web engine or remote content.
#:: Value:        Make installation and troubleshooting instructions available offline.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Read the bundled Markdown handbook offline without a web engine or remote content."""

import re
import sys
from pathlib import Path

from gi.repository import GdkPixbuf, Pango

from .widgets import (
    Gdk,
    GLib,
    Gtk,
    box,
    button,
    fit_window,
    icon_button,
    label,
    pack,
    scroll,
)


def handbook():
    """Find a checkout, staged Debian package, or Python prefix installation."""
    module = Path(__file__).resolve()
    source = module.parents[1] / "doc/HELP.md"
    if source.is_file():
        return source

    for root in (*module.parents, Path(sys.prefix)):
        path = root / "share/doc/rtd-vw/HELP.md"
        if path.is_file():
            return path

    raise FileNotFoundError(
        "The offline user guide is missing. Reinstall RTD Workstation to restore Help."
    )


def chapters(markdown):
    """Split the bundled guide into navigable chapters."""
    parts = re.split(r"^## (.+)$", markdown, flags=re.MULTILINE)
    if len(parts) < 3:
        raise ValueError("No topics found in the workstation user guide.")
    return list(zip(parts[1::2], parts[2::2]))


def anchor(title):
    """Normalize a heading for internal links."""
    return re.sub(r"[^a-z0-9 -]", "", title.lower()).replace(" ", "-")


def inline(line):
    """Render a small Markdown subset, accepting links only to local chapters."""
    parts = []

    for token in re.split(r"(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\(#[a-z0-9-]+\))", line):
        link = re.fullmatch(r"\[([^\]]+)\]\(#([a-z0-9-]+)\)", token)
        if link:
            parts.append(f'<a href="#{link[2]}">{GLib.markup_escape_text(link[1])}</a>')
        elif token.startswith("**") and token.endswith("**") and len(token) > 4:
            parts.append("<b>" + GLib.markup_escape_text(token[2:-2]) + "</b>")
        elif token.startswith("`") and token.endswith("`") and len(token) > 2:
            parts.append("<tt>" + GLib.markup_escape_text(token[1:-1]) + "</tt>")
        else:
            parts.append(GLib.markup_escape_text(token))

    return "".join(parts)


class Guide(Gtk.Window):
    def __init__(self, parent):
        """Load the local guide and create its navigation controls."""
        path = handbook()
        self.topics = chapters(path.read_text(encoding="utf-8"))
        self.directory = path.parent / "images"
        super().__init__(
            transient_for=parent, destroy_with_parent=True, title="RTD Workstation Help"
        )
        self.get_style_context().add_class("rtd")
        fit_window(self, 1000, 710)
        header = Gtk.HeaderBar(title="Workstation Help", show_close_button=True)
        self.set_titlebar(header)
        self.search = Gtk.SearchEntry(placeholder_text="Search help…", width_chars=23)
        self.search.get_accessible().set_name("Search all help topics")
        header.pack_start(
            icon_button(
                "go-home-symbolic",
                "Start here (Ctrl+Home)",
                lambda: self.jump("#start-here"),
            )
        )
        header.pack_start(self.search)
        self.counter = label("", "muted")
        header.pack_end(self.counter)
        panes = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.add(panes)
        self.index = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.index.get_accessible().set_name("Help topics")
        rail = scroll(self.index)
        rail.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        rail.get_style_context().add_class("rail")
        panes.pack1(rail, False, False)
        panes.set_position(265)
        self.page = box(True, 13, 24)
        self.reader = scroll(self.page)
        self.reader.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        panes.pack2(self.reader, True, True)
        self.index.connect("row-selected", self.selected)
        self.search.connect("changed", self.filter_topics)
        self.search.connect("activate", lambda *_: self.index.grab_focus())
        self.connect("key-press-event", self.key_pressed)
        self.filter_topics()
        self.show_all()

    def key_pressed(self, widget, event):
        """Handle keyboard navigation in the handbook."""
        if event.state & Gdk.ModifierType.CONTROL_MASK:
            if event.keyval == Gdk.KEY_Home:
                return self.jump("#start-here")
            if event.keyval == Gdk.KEY_f:
                self.search.grab_focus()
                self.search.select_region(0, -1)
                return True
            if event.keyval == Gdk.KEY_w:
                self.close()
                return True
        if event.keyval == Gdk.KEY_Escape:
            if self.search.get_text():
                self.search.set_text("")
            else:
                self.close()
            return True
        return False

    def filter_topics(self, *_):
        """Limit topics to the current search text."""
        words = self.search.get_text().casefold().split()

        for row in self.index.get_children():
            row.destroy()

        matches = []

        for title, body in self.topics:
            text = (title + " " + body).casefold()
            if all(word in text for word in words):
                matches.append((title, body))

        matches.sort(key=lambda t: not all(w in t[0].casefold() for w in words))

        for title, body in matches:
            row = Gtk.ListBoxRow()
            row.topic = (title, body)
            caption = label(title)
            caption.set_line_wrap(True)
            caption.set_max_width_chars(24)
            caption.set_margin_start(14)
            caption.set_margin_end(10)
            caption.set_margin_top(9)
            caption.set_margin_bottom(9)
            row.add(caption)
            self.index.add(row)

        self.counter.set_text(f"{len(matches)} of {len(self.topics)} topics")
        self.index.show_all()
        if matches:
            self.index.select_row(self.index.get_row_at_index(0))
        else:
            self.render(
                "No matching topics",
                "Try a shorter search, such as **ISO**, **clipboard** or **clone**. Press Escape to clear your search.",
            )

    def selected(self, listing, row):
        """Open the selected topic."""
        if row:
            self.render(*row.topic)

    def jump(self, target):
        """Navigate to an internal guide link."""
        self.search.set_text("")

        for row in self.index.get_children():
            if "#" + anchor(row.topic[0]) == target:
                self.index.select_row(row)
                row.grab_focus()
                self.reader.get_vadjustment().set_value(0)
                break

        return True  # Never hand a help link to a browser.

    def paragraph(self, text, style=None):
        """Render a paragraph in the document view."""
        w = label("", style)
        w.set_markup(inline(text))
        w.connect("activate-link", lambda _, target: self.jump(target))
        w.set_line_wrap(True)
        w.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        w.set_max_width_chars(68)
        w.set_selectable(True)
        pack(self.page, w)

    def render(self, title, body):
        """Populate the chapter view from Markdown."""

        for item in self.page.get_children():
            item.destroy()

        self.paragraph(title, "page-title")

        for line in body.strip().splitlines():
            if not line:
                continue
            image = re.fullmatch(r"!\[([^]]+)\]\(images/([\w-]+\.png)\)", line)
            if image:
                self.screenshot(*image.groups())
            elif line.startswith("### "):
                self.paragraph(line[4:], "heading")
            else:
                self.paragraph(re.sub(r"^- ", "•  ", line))

        self.page.show_all()
        self.reader.get_vadjustment().set_value(0)

    def screenshot(self, caption, name):
        """Load an image from the guide assets."""
        try:
            pix = GdkPixbuf.Pixbuf.new_from_file(str(self.directory / name))
        except GLib.Error:
            self.paragraph("Image unavailable: " + caption, "muted")
            return

        def enlarge():
            """Open an enlarged screenshot viewer."""
            dialog = Gtk.Dialog(title=caption, transient_for=self, modal=True)
            fit_window(dialog, 930, 650)
            dialog.add_button("Close", Gtk.ResponseType.CLOSE)
            dialog.get_content_area().pack_start(
                scroll(Gtk.Image.new_from_pixbuf(pix)), True, True, 0
            )
            dialog.show_all()
            dialog.run()
            dialog.destroy()

        preview = button("", enlarge, style="flat")
        preview.get_accessible().set_name("Enlarge: " + caption)
        preview.set_tooltip_text("Show at full size")
        area = Gtk.DrawingArea()

        def draw(widget, ctx):
            """Paint the scaled guide image."""
            width = min(pix.get_width(), widget.get_allocated_width())
            factor = width / pix.get_width()
            ctx.translate((widget.get_allocated_width() - width) / 2, 0)
            ctx.scale(factor, factor)
            Gdk.cairo_set_source_pixbuf(ctx, pix, 0, 0)
            ctx.paint()

        def fit(widget, allocation):
            """Fit the image to the available space."""
            width = min(pix.get_width(), allocation.width)
            height = round(width * pix.get_height() / pix.get_width())
            # GTK can discard resize requests issued inside size-allocate.
            if widget.get_size_request().height != height:
                GLib.idle_add(widget.set_size_request, -1, height)

        area.connect("size-allocate", fit)
        area.connect("draw", draw)
        preview.add(area)
        pack(self.page, preview)
        self.paragraph(caption + " · Click to enlarge", "muted")
