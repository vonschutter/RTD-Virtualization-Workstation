"""Small bounded series; gaps and counter resets are not zero CPU usage."""

from collections import deque

from .widgets import Gtk


class Usage(Gtk.DrawingArea):
    def __init__(self):
        super().__init__()
        self.points = deque(maxlen=60)
        self.previous = None
        self.set_size_request(260, 145)
        self.connect("draw", self.draw_series)

    def sample(self, vm):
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
