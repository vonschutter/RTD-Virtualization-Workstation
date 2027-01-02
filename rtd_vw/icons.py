#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  icons.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Draw compact OS badges locally so remote inventories need no icon downloads.
#:: Value:        Keep inventory rendering independent of guest network access.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Draw compact OS badges locally so remote inventories need no icon downloads."""

from functools import lru_cache
from math import tau

import cairo

from .widgets import Gdk

BADGES = {
    "zorin": ("Z", "1862ad"),
    "kali": ("K", "375180"),
    "ubuntu": ("U", "d74714"),
    "debian": ("D", "b51049"),
    "fedora": ("f", "2863a5"),
    "opensuse": ("oS", "257451"),
    "sles": ("S", "11605a"),
    "windows": ("", "116bd3"),
    "rhel": ("RH", "b61717"),
    "centos": ("C", "792e93"),
    "rocky": ("R", "127864"),
    "almalinux": ("Al", "15638b"),
    "freebsd": ("B", "a62d20"),
    "archlinux": ("A", "1474a2"),
}


@lru_cache(maxsize=40)
def guest(system, template=False):
    """Draw an operating system badge from guest metadata."""
    text, color = BADGES.get(system, ("VM", "526275"))
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 22, 22)
    ctx = cairo.Context(surface)
    ctx.set_source_rgb(*(v / 255 for v in bytes.fromhex(color)))
    if template:
        ctx.move_to(2, 0)
        ctx.line_to(14, 0)
        ctx.line_to(20, 6)
        ctx.line_to(20, 22)
        ctx.line_to(2, 22)
        ctx.close_path()
    else:
        ctx.arc(11, 11, 10, 0, 6.284)
    ctx.fill()
    ctx.set_source_rgb(1, 1, 1)
    if template:
        ctx.move_to(14, 1)
        ctx.line_to(19, 6)
        ctx.line_to(14, 6)
        ctx.close_path()
        ctx.fill()
        ctx.translate(0, 2)
    if system == "ubuntu":
        ctx.translate(11, 11)
        ctx.set_line_width(2)

        for _ in range(3):
            ctx.rotate(tau / 3)
            ctx.arc(0, 0, 4.7, 0.20, tau / 3 - 0.20)
            ctx.stroke()
            ctx.arc(7, 0, 1.45, 0, tau)
            ctx.fill()

    elif system == "debian":
        ctx.set_line_width(1.6)
        ctx.move_to(12, 18)
        ctx.curve_to(3, 14, 5, 4, 12, 5)
        ctx.curve_to(20, 6, 16, 16, 11, 13)
        ctx.curve_to(8, 11, 10, 8, 12, 9)
        ctx.stroke()
    elif system in ("opensuse", "sles"):
        ctx.set_line_width(1.4)
        ctx.arc(7.5, 12, 3, 0, tau)
        ctx.stroke()
        ctx.move_to(6, 9)
        ctx.curve_to(10, 4, 18, 6, 18, 12)
        ctx.line_to(12, 12)
        ctx.line_to(11, 15)
        ctx.line_to(9, 15)
        ctx.close_path()
        ctx.fill()
        ctx.set_source_rgb(0.1, 0.4, 0.3)
        ctx.arc(15, 9, 1, 0, tau)
        ctx.fill()
    elif system == "windows":

        for x in (5, 12):

            for y in (5, 12):
                ctx.rectangle(x, y, 5, 5)

        ctx.fill()
    else:
        ctx.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        ctx.set_font_size(10 if len(text) > 1 else 14)
        x, y, w, h, *_ = ctx.text_extents(text)
        ctx.move_to(11 - x - w / 2, 11 - y - h / 2)
        ctx.show_text(text)
    return Gdk.pixbuf_get_from_surface(surface, 0, 0, 22, 22)
