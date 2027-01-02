#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  background.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Small bounded daemon queues: slow remote probes must not block GTK or exit.
#:: Value:        Bound work submitted from the desktop event loop.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Small bounded daemon queues: slow remote probes must not block GTK or exit."""

import logging
from queue import Queue, Full
from threading import Lock, Thread


class Pool:
    def __init__(self, name, limit, backlog=64):
        """Create a bounded queue and reserve a limit for daemon workers."""
        self.queue = Queue(backlog)
        self.name, self.limit = name, limit
        self.lock = Lock()
        self.workers = 0

    def submit(self, fn):
        """Queue a job without blocking and return false if the backlog is full."""
        try:
            self.queue.put_nowait(fn)
        except Full:
            return False
        with self.lock:
            if self.workers < self.limit:
                Thread(target=self._run, name=self.name, daemon=True).start()
                self.workers += 1
        return True

    def _run(self):
        """Process queued jobs and release references even after a failure."""

        while True:
            fn = self.queue.get()
            try:
                fn()
            except Exception:
                logging.exception("Background operation failed")
            finally:
                self.queue.task_done()
                del fn  # Do not keep a dialog or job payload while idle.


operations = Pool("rtd-operation", 6)
journals = Pool("rtd-journal", 4)
graphics = Pool("rtd-display", 3)
