"""Run explicitly approved browser jobs without blocking HTTP requests."""
from threading import Thread
import traceback


class BrowserWorker:
    """Methods other than run() are called with the dashboard action lock held.

    Automatic continuation is limited to IDs explicitly approved in this
    dashboard session. Older/manual CLI jobs still require manual execution.
    """
    def __init__(self, queue, lock):
        self.queue = queue
        self.lock = lock
        self.approved = set()
        self.thread = None
        self.closing = False

    def active(self):
        return self.thread is not None

    def submit(self, identifier):
        if self.closing:
            raise RuntimeError("worker closing")
        self.approved.add(identifier)
        self.kick()

    def claim_next(self, manual=False):
        if self.closing:
            return None
        if manual:
            job = self.queue.claim()
        else:
            jobs = self.queue.jobs()
            pending = next((j for j in jobs if j["state"] == "pending"), None)
            if pending is None or pending["id"] not in self.approved:
                return None
            job = self.queue.claim(pending["id"])
        if job is not None:
            self.approved.discard(job["id"])
        return job

    def kick(self, manual=False):
        if self.closing or self.active():
            return False
        job = self.claim_next(manual)
        if job is None:
            return False
        self.thread = Thread(target=self.run, args=(job,), name="cognitive-os-worker", daemon=False)
        try:
            self.thread.start()
        except RuntimeError:
            self.thread = None
            self.queue.finish(job["id"], "interrupted")
            raise
        return True

    def run(self, job):
        try:
            while job is not None:
                self.queue.execute_claimed(job)
                with self.lock:
                    job = self.claim_next()
                    if job is None:
                        self.thread = None
                        return
        except Exception:
            # Do not retry or clear a possibly running claim automatically.
            traceback.print_exc()
            with self.lock:
                self.thread = None
