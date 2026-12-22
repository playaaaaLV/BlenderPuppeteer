# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs work from the server's threads on Blender's main thread.

bpy may only be used from the main thread, and bpy.app.timers.register is not
thread-safe either, so one timer is registered on the main thread and drains a queue.
"""

import queue
import threading

import bpy

IDLE_INTERVAL = 0.05
RENDERING_INTERVAL = 0.5


class Job:
    """One call waiting for the main thread. `result` is set once `wait` returns True."""

    def __init__(self, function):
        self._function = function
        self._done = threading.Event()
        self._lock = threading.Lock()
        self._claimed = False
        self.result = None

    def _claim(self):
        with self._lock:
            claimed, self._claimed = self._claimed, True
            return not claimed

    @property
    def started(self):
        return self._claimed

    def run(self):
        if self._claim():
            self.result = self._function()
            self._done.set()

    def cancel(self, result=None):
        """Drop the job if it has not started. Returns False if it has."""
        if not self._claim():
            return False
        self.result = result
        self._done.set()
        return True

    def wait(self, timeout):
        return self._done.wait(timeout)


_jobs = queue.SimpleQueue()


def submit(function):
    """Queue `function` for the main thread. It must not raise."""
    job = Job(function)
    _jobs.put(job)
    return job


def _drain():
    # Changing data while a render job reads it can crash Blender.
    if bpy.app.is_job_running("RENDER"):
        return RENDERING_INTERVAL
    try:
        job = _jobs.get_nowait()
    except queue.Empty:
        return IDLE_INTERVAL
    job.run()
    return 0.0  # one job per tick, so the window redraws in between


def start():
    if not bpy.app.timers.is_registered(_drain):
        bpy.app.timers.register(_drain, persistent=True)


def stop(result):
    """Stop draining and finish every waiting job with `result`."""
    if bpy.app.timers.is_registered(_drain):
        bpy.app.timers.unregister(_drain)
    while True:
        try:
            _jobs.get_nowait().cancel(result)
        except queue.Empty:
            return
