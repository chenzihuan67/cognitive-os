"""Run explicitly approved browser jobs without blocking HTTP requests."""
from threading import Thread
import traceback


class BrowserWorker:
    """Methods other than run() are called with the dashboard action lock held.

    Automatic continuation is limited to IDs explicitly approved in this
    dashboard session. Older/manual CLI jobs still require manual execution.
    """
    def __init__(self, queue, lock, runtime=None):
        self.queue = queue
        self.lock = lock
        self.approved = set()
        self.thread = None
        self.closing = False
        self.runtime = runtime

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
        jobs = self.queue.jobs()
        pending = next((j for j in jobs if j["state"] == "pending"), None)
        if pending is None or (not manual and pending["id"] not in self.approved):
            return None
        # Check each continuation too. A previously approved GPU job must
        # remain pending if a transfer was interrupted behind a CPU job.
        if (self.runtime is not None and pending["project"] in ("llm_chat","llm_sample","sd_sample")
                and self.runtime.shared_busy()):
            return None
        # A concurrent queue change must never substitute a different job.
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
                if self.runtime is not None:
                    try:
                        self.runtime.prepare(job)
                    except Exception as exc:
                        self.queue.finish(job["id"], "failed", error=str(exc))
                    else:
                        self.queue.execute_claimed(job)
                    finally:
                        self.runtime.completed()
                else:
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
