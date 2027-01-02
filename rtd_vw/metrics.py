#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  metrics.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Small bounded series; gaps and counter resets are not zero CPU usage.
#:: Value:        Distinguish missing samples from genuine idle time.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Small bounded series; gaps and counter resets are not zero CPU usage."""

import json
import time
from collections import deque

from gi.repository import Gio

from . import transport
from .widgets import GLib, Gtk, box, label, pack, spread


class Usage(Gtk.DrawingArea):
    def __init__(self):
        """Initialize bounded sample history."""
        super().__init__()
        self.points = deque(maxlen=60)
        self.previous = None
        self.set_size_request(260, 145)
        self.connect("draw", self.draw_series)

    def sample(self, vm):
        """Add a sample while preserving measurement gaps."""
        if not vm or vm["state"] != "Running":
            self.previous = None
            return
        now = vm["sample_ns"]
        if self.previous:
            then, counter = self.previous
            elapsed = now - then
            if elapsed <= 0:
                return
            if vm["time_ns"] >= counter:
                value = (vm["time_ns"] - counter) / elapsed / max(1, vm["cpu"])
                self.points.append(min(1, value))
                self.set_tooltip_text(f"CPU {value:.1%} of allocated capacity")
                self.queue_draw()
        self.previous = (now, vm["time_ns"])

    def draw_series(self, widget, ctx):
        """Plot visible samples without connecting missing values."""
        width, height = self.get_allocated_width(), self.get_allocated_height()
        ctx.set_source_rgba(0.4, 0.55, 0.6, 0.35)

        for i in range(5):
            ctx.move_to(0, i * (height - 1) / 4)
            ctx.line_to(width, i * (height - 1) / 4)

        ctx.stroke()
        ctx.set_source_rgb(0.12, 0.68, 0.59)
        ctx.set_line_width(2)

        for i, val in enumerate(self.points):
            ctx.line_to(
                (60 - len(self.points) + i) * width / 59, (1 - val) * (height - 2) + 1
            )

        ctx.stroke()


# Sent over the existing strict SSH transport or run by the local interpreter.
# Keep this probe stdlib-only: no agent installation or locale-sensitive tools.
PROBE = """
import json, os, select, sys
while True:
    cpu = memory = disk = None
    try:
        with open('/proc/stat') as f:
            ticks = list(map(int, f.readline().split()[1:9]))
        # Guest time is already counted in user/nice. Treat I/O wait as idle.
        total = sum(ticks)
        cpu = [total - ticks[3] - ticks[4], total]
    except (OSError, ValueError, IndexError):
        pass
    try:
        with open('/proc/meminfo') as f:
            mem = {key: int(value.split()[0]) for key, value in
                   (line.split(':', 1) for line in f)}
        memory = [(mem['MemTotal'] - mem['MemAvailable']) * 1024, mem['MemTotal'] * 1024]
    except (OSError, KeyError, ValueError, IndexError):
        pass
    try:
        if sys.argv[1]:
            fs = os.statvfs(sys.argv[1])
            disk = [(fs.f_blocks - fs.f_bfree) * fs.f_frsize, fs.f_blocks * fs.f_frsize]
    except OSError:
        pass
    print(json.dumps([cpu, memory, disk]), flush=True)
    if select.select([sys.stdin], [], [], 2)[0]:
        break
"""


def cpu_fraction(previous, current):
    """Convert valid counter deltas to a CPU fraction."""
    if not previous or not current:
        return None
    busy = current[0] - previous[0]
    elapsed = current[1] - previous[1]
    return busy / elapsed if elapsed > 0 and 0 <= busy <= elapsed else None


def capacity(pair):
    """Format the capacity measurement for display."""
    if not pair or not pair[1]:
        return None, "Unavailable"
    used, total = pair
    unit, scale = ("TiB", 2**40) if total >= 2**40 else ("GiB", 2**30)
    return used / total, f"{used / scale:.1f} / {total / scale:.1f} {unit}"


class Sparkline(Gtk.DrawingArea):
    """Fixed 0–100% scale, one minute of history, with gaps for missing samples."""

    def __init__(self, points, color):
        """Initialize the history graph."""
        super().__init__()
        self.points, self.color = points, color
        self.set_size_request(80, 46)
        self.connect("draw", self.draw_history)

    def draw_history(self, widget, ctx):
        """Draw the current time series."""
        width, height = self.get_allocated_width(), self.get_allocated_height()
        ctx.set_source_rgba(*self.color, 0.17)

        for y in (2, height / 2, height - 2):
            ctx.move_to(0, y)
            ctx.line_to(width, y)

        ctx.stroke()
        step = (width - 6) / (self.points.maxlen - 1)
        ctx.set_line_width(2)

        for i, value in enumerate(self.points):
            if value is None:
                continue
            x = width - 3 - (len(self.points) - i - 1) * step
            y = height - 3 - value * (height - 6)
            if i and self.points[i - 1] is not None:
                ctx.line_to(x, y)
            else:
                ctx.move_to(x, y)

        ctx.set_source_rgb(*self.color)
        ctx.stroke()
        if self.points and self.points[-1] is not None:
            ctx.arc(x, y, 3, 0, 6.29)
            ctx.fill()


class HostMonitor:
    """One asynchronous stream per displayed host, independent of inventory refresh."""

    def __init__(self, uri, path):
        """Initialize host monitoring state."""
        self.uri, self.path = uri, path
        self.history = [deque(maxlen=31) for _ in range(3)]
        self.process = self.previous = None
        self.deadline = self.retry_at = 0
        self.values = [(None, "Collecting…")] * 3
        self.last_sample = None

    def panel(self, cpus):
        """Create a panel for a group of metrics."""
        self.cpus = cpus
        self.widgets = []
        row = box(False, 20)
        row.set_homogeneous(True)

        for points, (title, color, hint) in zip(
            self.history,
            (
                (
                    "CPU",
                    (0.12, 0.55, 0.91),
                    "Host CPU utilization across all logical processors",
                ),
                (
                    "Memory",
                    (0.10, 0.67, 0.53),
                    "RAM in use, excluding available and reclaimable memory",
                ),
                (
                    "Disk",
                    (0.77, 0.48, 0.12),
                    (
                        "Host root filesystem: /"
                        if self.path == "/"
                        else f"Filesystem holding VM disks: {self.path}"
                    )
                    if self.path
                    else "No active VM disk folder",
                ),
            ),
        ):
            percent = label("", "heading")
            caption = label("", "muted")
            caption.set_ellipsize(3)
            chart = Sparkline(points, color)
            column = pack(
                box(True, 4), spread(label(title, "heading"), percent), chart, caption
            )
            column.set_tooltip_text(hint + "\nLast minute · updated every 2 seconds")
            self.widgets.append((percent, caption, chart))
            row.pack_start(column, True, True, 0)

        self.render()
        return row

    def render(self):
        """Refresh the visible metric readouts."""

        for (percent, caption, chart), (value, text) in zip(self.widgets, self.values):
            percent.set_text("—" if value is None else f"{value:.0%}")
            caption.set_text(text)
            chart.queue_draw()

    def sample(self, cpu, memory, disk):
        """Request a measurement for the selected resource."""
        self.last_sample = time.monotonic()
        fraction = cpu_fraction(self.previous, cpu)
        self.previous = cpu
        self.values = [
            (fraction, f"{self.cpus} logical CPUs" if cpu else "Unavailable"),
            capacity(memory),
            capacity(disk),
        ]

        for points, (value, _) in zip(self.history, self.values):
            points.append(value)

        self.render()

    def tick(self):
        """Schedule the next monitoring sample."""
        now = time.monotonic()
        if self.process:
            if now > self.deadline:
                self.failed()
            return
        if now < self.retry_at:
            return
        if self.last_sample and now - self.last_sample > 8:

            for series in self.history:
                series.clear()

            self.last_sample = None
            self.values = [(None, "Collecting…")] * 3
            self.render()
        flags = Gio.SubprocessFlags
        try:
            self.process = Gio.Subprocess.new(
                transport.python(self.uri, PROBE, self.path),
                flags.STDIN_PIPE | flags.STDOUT_PIPE | flags.STDERR_SILENCE,
            )
            self.deadline = now + 18
            stream = Gio.DataInputStream.new(self.process.get_stdout_pipe())
            self.read(stream)
        except (GLib.Error, ValueError):
            self.failed()

    def read(self, stream):
        """Read host counters outside the UI thread."""
        stream.read_line_async(GLib.PRIORITY_DEFAULT, None, self.received, self.process)

    def received(self, stream, result, process):
        """Incorporate the completed measurement."""
        if process is not self.process:
            return
        try:
            line, _ = stream.read_line_finish_utf8(result)
            if not line:
                return self.failed()
            cpu, memory, disk = json.loads(line)
            self.sample(cpu, memory, disk)
        except (GLib.Error, ValueError, TypeError, IndexError, KeyError, OverflowError):
            return self.failed()
        self.deadline = time.monotonic() + 8
        self.read(stream)

    def failed(self):
        """Record a gap when measurement fails."""
        self.stop()
        self.retry_at = time.monotonic() + 12
        self.sample(None, None, None)

    def stop(self):
        """Stop sampling and release the timer."""
        if self.process:
            self.process.force_exit()
            self.process = None
        self.previous = None
