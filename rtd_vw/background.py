"""Small bounded daemon queues: slow remote probes must not block GTK or exit."""

import logging
from queue import Queue, Full
from threading import Lock, Thread


class Pool:
    def __init__(self, name, limit, backlog=64):
        self.queue = Queue(backlog)
        self.name, self.limit = name, limit
        self.lock = Lock()
        self.workers = 0

    def submit(self, fn):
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
