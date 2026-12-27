"""Local owner extension for a selected, already open Studio project.

The host can cancel the review but can never retrieve its data. It keeps
only a constant CPU task and its own ordinary lifecycle. No new endpoint.
"""

from concurrent.futures import ThreadPoolExecutor
import json
import re
from uuid import uuid4

from media_lab.portable import digest, require
from . import coverage, studio_review

_MARKER = b"id,amount\nowner_review,1\n"


class _Stopped(ValueError):
    """Cooperative local cancellation, distinct from a failed cleanup."""


def _sources(spec):
    """Resolve every requested source, even reel members outside the cut."""
    if spec["kind"] in ("ordered_frames", "sound"):
        return (spec["item"],)
    if spec["kind"] == "reel_cues":
        return tuple(spec["keys"])
    if spec["kind"] == "paired":
        from .studio_lessons import Request

        request = Request.freeze(
            "public",
            *spec["profiles"],
            spec["examples"],
            spec["additions"],
            spec["cases"],
            False,
            spec["allow_full_decode"],
            True,
            spec.get("check_removals", False),
        )
        return tuple(row[0] for group in request.groups for row in group)
    _, selection = coverage._windows(
        "public", spec["windows"], separate_windows=spec["separate_windows"]
    )
    return tuple(key for key, _ in selection)


def review(app, project, owner, grant, *, decide):
    """Open exactly one local review; acceptance only acknowledges the request.

    Trusted host code supplies the Studio object, the selected project id,
    and a local decision callback. Never read them from a media project.
    """
    require(callable(decide))
    return _review(
        app, project, owner, grant, choose=lambda preview, live: decide(preview)
    )


def _review(app, project, owner, grant, *, choose, cancelled=lambda: False):
    """Internal adapter for an interruptible local display. Never hold a DB
    transaction while waiting for the owner to decide.
    """
    from cognitive_os.studio import Studio, check, fetch

    require(isinstance(app, Studio) and callable(choose))
    require(type(project) is str and re.fullmatch("[a-f0-9]{32}", project))
    plan = studio_review.prepare(owner, grant)
    spec = plan["grant"]
    clock = coverage._owner_clock(owner._view)
    deadline = coverage._Expiry(clock, spec["expires"])
    keys = _sources(spec)
    ident = uuid4().hex

    def bound(db):
        task = fetch(db, ident)
        record = check(task)
        require(
            task["project"] == project
            and task["input"] == _MARKER
            and record["kind"] == "report"
            and record["lane"] == "cpu"
            and record["name"] == "owner review"
            and db.execute(
                "SELECT closed FROM projects WHERE id=?", (project,)
            ).fetchone()[0]
            == 0,
            "unrelated Studio request",
        )
        return task, record

    def check_open():
        if cancelled():
            raise _Stopped("review closed")
        deadline.check()

    def guard(db):
        task, record = bound(db)
        require(
            task["state"] == "review"
            and not task["revoked"]
            and task["hash"] == checksum
            and record["owner"] == app.policy("report", "owner review"),
            "Studio review ended",
        )
        check_open()

    def active():
        with app.transaction(False) as db:
            guard(db)

    def source(db):
        require(
            studio_review._stamp(owner._view, db, spec) == plan["binding"],
            "stale review",
        )
        check_open()

    def live():
        with owner._view.transaction() as (db, _):
            source(db)
            active()

    def present(preview):
        live()
        return choose(preview, live)

    def discard():
        # Do not close a shared Studio project or decide a different job.
        with app.transaction(False) as db:
            if not db.execute("SELECT 1 FROM tasks WHERE id=?", (ident,)).fetchone():
                return
            task = fetch(db, ident)
            if task["revoked"] or task["state"] not in ("queued", "review"):
                return
            bound(db)
        try:
            app.decide(ident, "revoke")
        except ValueError:
            # A competing owner decision may already have ended the request.
            with app.transaction(False) as db:
                if fetch(db, ident)["state"] in ("queued", "review"):
                    raise

    # The host receives neither grants nor computed values. The ordinary
    # report is permanently readable after acceptance, even after close.
    accepted = False
    try:
        # A wrong-purpose request must not even leave a host marker.
        with owner._view.transaction() as (db, doc):
            source(db)
            items = doc["items"]
            require(
                all(
                    key in items
                    and items[key]["scope"] == "public"
                    and items[key]["assets"][0]["kind"] in ("mp4", "mov")
                    for key in keys
                ),
                "unavailable selection",
            )
            check_open()
            app.submit(project, ident, "report", _MARKER, name="owner review")
        # A console interrupt reaches the main thread. Let Studio finish
        # its short synchronous CPU transition before discarding the marker.
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(app.run, ident).result()
        suffix, data = app.result(ident, preview=True)
        require(
            suffix == "json"
            and json.loads(data)
            == {"owner_review": {"rows": 1, "known_sum": 1, "missing": 0}}
        )
        checksum = digest(data)
        active()
        pending = studio_review._Pending(plan)
        pending._view._event_clock = clock
        result = studio_review._once(pending, spec, decide=present, host_guard=active)
        if result["status"] == "declined":
            return result
        require(result["status"] == "report_accepted")
        # Do not return a stale temporary result if withdrawal or retirement
        # happened during the callback or when tearing down the scratch job.
        with owner._view.transaction() as (db, _):
            source(db)
            app.decide(ident, "accept", checksum, guard=guard)
            accepted = True
        deadline.check()
        return result
    finally:
        if not accepted:
            discard()
