"""Thin loopback-only Ollama install & inference bridge for task_core.Core.

Reuses Ollama HTTP/NDJSON conventions and pinned-digest fail-closed rules
from cognitive_os.ollama_adapter / studio_install. Never connects to non-loopback
hosts, never auto-accepts or auto-grants model permissions, and always holds
Core resource leases on uncertain outcomes until explicit owner confirm_stopped.
"""
from http.client import HTTPConnection, HTTPException
import json
import re
import sqlite3
from time import monotonic, sleep
from uuid import uuid4
from types import SimpleNamespace

from . import Core, check_hash, digest, event, fetch, identifier, inspection, installation, integer
from ..ollama_adapter import MAX_LINE_BYTES, decode_object, delete_receipt, pull_frames, pulling_layer, require_complete
from ..ollama_adapter import engine_counter, local_metadata
from ..ollama_adapter import IncompleteText, UnconfirmedModel, UnconfirmedVersion, catalog_digest, catalog_key

PULL_NODE = "local-ollama-installer"
INFER_NODE = "local-ollama-inference"
MAX_BODY_BYTES = 4 * 1024 * 1024


def pull_pin(model, expected_digest):
    check_hash(expected_digest)
    if not isinstance(model, str) or not 1 <= len(model) <= 128:
        raise ValueError("invalid model tag")
    return digest(f"ollama-pull-v1:{model}:{expected_digest}".encode())


def infer_pin(model, expected_digest):
    check_hash(expected_digest)
    if not isinstance(model, str) or not 1 <= len(model) <= 128:
        raise ValueError("invalid model tag")
    return digest(f"ollama-infer-v1:{model}:{expected_digest}".encode())


def _local_key(model):
    key = catalog_key(model)
    if not key or key.endswith((":cloud", "-cloud")):
        raise UnconfirmedVersion("local model required")
    return key


def _check_input(core, task, data):
    # Local caller errors must not consume the attempt or leave a possible-send
    # lease. Core still verifies the current grant and input at dispatch.
    with inspection.readonly(core.path) as db:
        _, spec = fetch(db, task)
        if spec["input_hash"] != digest(data):
            raise PermissionError("input differs from the authorized task")


def _layer_sizes(raw, expected_digest, expected_size):
    """No aggregate byte estimate unless a verified complete manifest is present."""
    if raw is None:
        return {}
    from ..studio_install import descriptors
    integer(expected_size)
    if type(raw) is not bytes or digest(raw) != expected_digest:
        raise ValueError("unverified pull manifest")
    data = decode_object(raw)
    if type(data.get("layers")) is not list or "config" not in data:
        raise ValueError("invalid manifest")
    sizes = {}
    try:
        items = descriptors(raw, SimpleNamespace(digest=expected_digest, size=expected_size))
        for item in items:
            key, size = item["digest"], item["size"]
            if sizes.setdefault(key, size) != size:
                raise ValueError("inconsistent layer size")
    except (KeyError, TypeError) as exc:
        raise ValueError("invalid descriptor") from exc
    if sum(sizes.values()) != expected_size:
        raise ValueError("wrong catalog size")
    return sizes


def _pull_receipt(attempt, model, expected_digest):
    return json.dumps(dict(attempt=attempt, model=model, digest=expected_digest, engine="ollama"),
                      sort_keys=True, separators=(",", ":")).encode()


def engine_busy(path):
    """Read-only check for a GPU lease or unconfirmed Ollama cleanup."""
    with inspection.readonly(path) as db:
        return _engine_busy(db)


def _engine_busy(db):
    return bool(inspection.cleanup_pending(db) or db.execute(
        "SELECT 1 FROM leases WHERE released IS NULL AND resource IN ('gpu:0','engine:ollama') LIMIT 1"
    ).fetchone())


def _selection_rows(db, selected):
    """Bind the original host selection to the ordered tasks and their historical grants."""
    if type(selected) is not list or not 1 <= len(selected) <= 5:
        raise ValueError("expected one to five pull tasks")
    previous = 0
    targets = set()
    for item in selected:
        if type(item) is not dict or set(item) != {"task", "model", "digest", "revision", "fingerprint"}:
            raise ValueError("unexpected pull selection")
        task, model, expected = item["task"], item["model"], item["digest"]
        identifier(task)
        integer(item["revision"])
        pin = pull_pin(model, expected)
        key = catalog_key(model)
        if (not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*:[a-z0-9][a-z0-9_.-]*", model)
                or key in targets or key.endswith((":cloud", "-cloud"))):
            raise ValueError("duplicate or nonlocal model")
        targets.add(key)
        row, spec = fetch(db, task)
        position = db.execute("SELECT rowid FROM tasks WHERE id=?", (task,)).fetchone()[0]
        raw = json.dumps(dict(model=model, digest=expected), sort_keys=True).encode()
        grant = db.execute("SELECT node,pin,fingerprint FROM grants WHERE task=? AND revision=?",
                           (task, item["revision"])).fetchone()
        if (position <= previous or spec["capability"] != installation.CAPABILITY
                or row["fingerprint"] != item["fingerprint"] or item["revision"] > row["revision"]
                or not grant or tuple(grant) != (PULL_NODE, pin, row["fingerprint"])
                or spec["input_hash"] != digest(raw) or spec["parent"] or spec["dependencies"]):
            raise PermissionError("stale or ineligible pull")
        previous = position
        yield item, row, pin, raw


def inspect_pull_selection(core, selected):
    """Ledger only. Never infer inventory, authorize a retry or skip an untouched blocked head."""
    if not isinstance(core, Core):
        raise ValueError("expected Core")
    with inspection.readonly(core.path) as db:
        return pull_selection_snapshot(db, selected)


def pull_selection_snapshot(db, selected):
    entries, tail = [], []
    blocked = False
    busy = _engine_busy(db)
    for item, row, pin, _ in _selection_rows(db, selected):
        changed = row["revision"] != item["revision"]
        latest = db.execute("SELECT id FROM attempts WHERE task=? ORDER BY rowid DESC LIMIT 1",
                            (row["id"],)).fetchone()
        attempted = latest is not None
        if (row["state"] not in inspection.STATES
                or (latest[0] if attempted else None) != row["current_attempt"]):
            raise ValueError("inconsistent pull attempt")
        if row["state"] in inspection.ACTIVE:
            blocked = True
        reason = "changed" if changed else "attempted" if attempted else "blocked"
        if not attempted and not changed and row["state"] in ("queued", "waiting_resource"):
            try:
                Core._grant(db, row, PULL_NODE, pin)
            except PermissionError:
                pass
            else:
                reason = "untouched"
        if reason == "untouched":
            tail.append(row["id"])
        elif reason != "attempted" or tail:
            blocked = True
        entries.append(dict(installation.status(db, row), model=item["model"],
                            selected_revision=item["revision"], reason=reason))
    return dict(read_only=True, engine_busy=busy, items=entries,
                candidate_tail=[] if blocked or busy else tail)


def _record_cleanup(db, task, attempt, pin, outcome):
    # A stopped attempt's original error is derived from its immutable stop.
    # The update supervisor can only read metadata, never the event payload.
    phase, error, source = db.execute(
        "SELECT a.phase,a.error,s.source FROM attempts a JOIN stops s ON a.id=s.attempt WHERE a.id=?",
        (attempt,)).fetchone()
    previous = source if phase == "failed" else None
    marker = "ollama_cleanup_pending"
    if error != (previous if outcome == "requested" else marker):
        raise ValueError("unexpected stopped attempt metadata")
    db.execute("UPDATE attempts SET error=? WHERE id=?", (marker if outcome == "requested" else previous, attempt))
    event(db, task, "ollama_cleanup_" + outcome, attempt, pin)


class OllamaBridge:
    def __init__(self, host="127.0.0.1", port=11434, *, timeout=10, inventory_only_chat=False):
        if host not in ("127.0.0.1", "localhost"):
            raise ValueError("OllamaBridge only allows loopback host")
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("invalid loopback port")
        self.host = host
        self.port = port
        self.timeout = timeout
        if type(inventory_only_chat) is not bool:
            raise ValueError("invalid chat scope")
        self.inventory_only_chat = inventory_only_chat
        self._chat_grants = {}

    def _request_json(self, method, path, payload=None):
        conn = HTTPConnection(self.host, self.port, timeout=self.timeout)
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
            headers = {"Content-Type": "application/json"} if body is not None else {}
            conn.request(method, path, body, headers)
            resp = conn.getresponse()
            raw = resp.read(MAX_BODY_BYTES + 1)
            if resp.status != 200:
                raise ValueError(f"Ollama HTTP {resp.status}")
            if len(raw) > MAX_BODY_BYTES:
                raise ValueError("Ollama response exceeds limit")
            require_complete(resp)
            if method == "DELETE":
                return delete_receipt(raw)
            return decode_object(raw) if raw else {}
        finally:
            conn.close()

    def _verify_model_digest(self, model, expected_digest, *, allow_absent=False, exclusive=False):
        """Aliases can veto an operation, but only an exact local tag can verify it."""
        key = _local_key(model)
        catalog = self._request_json("GET", "/api/tags")
        rows = catalog.get("models")
        if "error" in catalog or type(rows) is not list:
            raise UnconfirmedVersion("model inventory unavailable")
        found = False
        for row in rows:
            if type(row) is not dict or not catalog_key(row.get("name")):
                raise UnconfirmedVersion("invalid model inventory")
            name = row["name"]
            alias = row.get("model", name)
            if key not in (catalog_key(name), catalog_key(alias)):
                if exclusive and (catalog_key(name) != catalog_key(alias)
                                  or catalog_digest(row.get("digest")) in (None, expected_digest)):
                    raise UnconfirmedVersion("shared or ambiguous cleanup inventory")
                continue
            if (found or name != model or alias != model or not local_metadata(row)
                    or ("size" in row and not engine_counter(row["size"]))
                    or row.get("digest") not in (expected_digest, "sha256:" + expected_digest)):
                raise UnconfirmedVersion("ambiguous or changed local model")
            found = True
        if not found and not allow_absent:
            raise UnconfirmedVersion("missing local model")
        return found

    def pull_selected(self, core, selected, *, confirmed, stop, manifests=None):
        """Trusted local host only. Never replay a claimed attempt or skip a blocked head."""
        if (not isinstance(core, Core) or confirmed is not True or not callable(stop)
                or type(selected) is not list or not 1 <= len(selected) <= 5):
            raise PermissionError("explicit bounded pull selection required")
        if manifests is None:
            manifests = {}
        if type(manifests) is not dict or len(manifests) > len(selected):
            raise ValueError("expected a bounded host manifest map")
        pending = manifests.copy()
        queue = []
        with inspection.readonly(core.path) as db:
            for item, row, pin, raw in _selection_rows(db, selected):
                task, model, expected = item["task"], item["model"], item["digest"]
                if (row["state"] not in ("queued", "waiting_resource") or row["current_attempt"] is not None
                        or row["revision"] != item["revision"]
                        or db.execute("SELECT 1 FROM attempts WHERE task=? LIMIT 1", (task,)).fetchone()):
                    raise PermissionError("stale or ineligible pull")
                core._grant(db, row, PULL_NODE, pin)
                manifest, size = None, None
                if task in pending:
                    supplied = pending.pop(task)
                    if (type(supplied) is not tuple or len(supplied) != 2 or type(supplied[0]) is not bytes
                            or not 0 < len(supplied[0]) <= MAX_BODY_BYTES):
                        raise ValueError("invalid host manifest")
                    manifest, size = supplied
                    _layer_sizes(manifest, expected, size)
                queue.append((task, model, expected, raw, row["revision"], manifest, size))
        if pending:
            raise ValueError("manifest does not belong to the selection")
        review = []
        reason = "complete"
        for task, model, expected, raw, revision, manifest, size in queue:
            if stop() is not False:
                reason = "stopped"
                break
            if engine_busy(core.path):
                reason = "engine_busy"
                break
            if self._verify_model_digest(model, expected, allow_absent=True):
                reason = "already_present"
                break
            if stop() is not False:
                reason = "stopped"
                break
            result = self.pull_task(core, task, model=model, expected_digest=expected,
                                    manifest_bytes=manifest, expected_size=size, stop=stop,
                                    input_bytes=raw, expected_revision=revision, require_absent=True)
            if not result or result["state"] != "review":
                reason = "not_claimed"
                break
            review.append(task)
        return dict(review=review, remaining=[q[0] for q in queue[len(review):]], reason=reason)

    def pull_task(self, core, task, *, model, expected_digest, input_bytes, hook=None,
                  manifest_bytes=None, expected_size=None, expected_revision=None, require_absent=False,
                  stop=None):
        """Stream Ollama /api/pull under model.install.v1 leases, stopping at review."""
        if not isinstance(core, Core):
            raise ValueError("expected Core")
        pin = pull_pin(model, expected_digest)
        _local_key(model)
        if type(input_bytes) is not bytes or input_bytes != json.dumps(
                {"model": model, "digest": expected_digest}, sort_keys=True).encode():
            raise ValueError("pull input does not identify pinned model")
        if stop is not None and not callable(stop):
            raise ValueError("invalid stop callback")
        sizes = _layer_sizes(manifest_bytes, expected_digest, expected_size)
        _check_input(core, task, input_bytes)
        session = uuid4().hex
        ticket = core.claim_dispatch(task, PULL_NODE, pin, data=input_bytes, session=session,
                                     capability="model.install.v1",
                                     expected_revision=expected_revision)
        if ticket is None:
            return None
        try:
            report = installation.reporter(core, ticket)
            report("manifest_check")
            present = self._verify_model_digest(model, expected_digest, allow_absent=True)
            if require_absent and present:
                raise UnconfirmedVersion("inventory changed after selection")
            # The second inventory lookup may block. A stop after dispatch must
            # retain the lease for owner reconciliation, never report a fresh queue item.
            if stop is not None and stop() is not False:
                raise InterruptedError("pull stopped after claim, reconcile attempt")
            if not core.dispatch_current(ticket, PULL_NODE, pin):
                raise PermissionError("pull no longer authorized")
            conn = HTTPConnection(self.host, self.port, timeout=self.timeout)
            saw_success = False
            last_check = last_renewal = monotonic()
            counts = {}
            pending = None

            def check_stream(progress):
                # Whitespace and unrecognized messages can keep the HTTP connection
                # alive. Check cancellation, but reserve lease renewal for progress.
                nonlocal last_check, last_renewal
                now = monotonic()
                renew = progress and now - last_renewal >= 1
                if renew or now - last_check >= 1:
                    if not core.dispatch_current(ticket, PULL_NODE, pin):
                        raise PermissionError("pull no longer authorized")
                    last_check = now
                    if renew:
                        if not core.heartbeat(ticket):
                            raise PermissionError("pull no longer active")
                        last_renewal = now

            def flush_download():
                nonlocal pending
                if pending is not None:
                    report("downloading", *pending, flush=True)
                    pending = None

            try:
                body = json.dumps({"model": model, "stream": True}).encode("utf-8")
                conn.request("POST", "/api/pull", body, {"Content-Type": "application/json"})
                resp = conn.getresponse()
                if resp.status != 200:
                    raise ValueError(f"pull HTTP {resp.status}")
                for line in pull_frames(resp, check_stream):
                    if not line.strip():
                        check_stream(False)
                        continue
                    chunk = decode_object(line)
                    if "error" in chunk:
                        raise ValueError("pull stream reported error")
                    st = chunk.get("status", "")
                    total = chunk.get("total")
                    completed = chunk.get("completed")
                    layer = chunk.get("digest")
                    if saw_success:
                        raise ValueError("unexpected data after terminal status")
                    downloading = pulling_layer(st, layer)
                    check_stream(downloading or st in (
                        "pulling manifest", "verifying sha256 digest", "writing manifest", "success"))
                    if downloading:
                        if (isinstance(layer, str) and layer in sizes and type(total) is int
                                and total == sizes[layer] and type(completed) is int and 0 <= completed <= total):
                            counts[layer] = max(counts.get(layer, 0), completed)
                            pending = sum(counts.values()), sum(sizes.values())
                            report("downloading", *pending)
                        elif not counts:
                            report("downloading")
                    elif st in ("verifying sha256 digest", "writing manifest"):
                        flush_download()
                        report("engine_verifying")
                    elif st == "success":
                        saw_success = True
                        flush_download()
                    if hook is not None:
                        hook(ticket, session, st)
            finally:
                conn.close()
                flush_download()
            if not saw_success:
                raise ValueError("pull stream ended without success")
            report("download_complete")
            self._verify_model_digest(model, expected_digest)
            report("model_check")
            receipt = _pull_receipt(ticket.attempt, model, expected_digest)
            core.completed(ticket, PULL_NODE, pin, session, ticket.attempt, receipt)
            return core.status(core.owner, task)
        except Exception:
            core.lost(ticket)
            raise

    def review_pull(self, core, task, *, attempt, model, expected_digest, receipt_digest, accept, confirmed):
        """Host-only independent recheck. A pull verdict never grants inference or deletion."""
        if not isinstance(core, Core) or confirmed is not True or type(accept) is not bool:
            raise PermissionError("explicit review required")
        identifier(task)
        identifier(attempt)
        state = core.status(core.owner, task)
        if state["state"] != "review" or state["current_attempt"] != attempt:
            raise PermissionError("not the pending pull")
        record = core.attempt_record(core.owner, task, attempt)
        artifact = core.result(core.owner, task)
        spec = json.dumps({"model": model, "digest": expected_digest}, sort_keys=True).encode()
        receipt = _pull_receipt(attempt, model, expected_digest)
        if (record["node"] != PULL_NODE or record["pin"] != pull_pin(model, expected_digest)
                or record["input_hash"] != digest(spec) or artifact["artifact_ref"] != attempt
                or artifact["digest"] != receipt_digest or digest(receipt) != receipt_digest):
            raise PermissionError("wrong pull receipt")
        if accept:
            self._verify_model_digest(model, expected_digest)
        evidence = digest(json.dumps(dict(task=task, attempt=attempt, receipt=receipt_digest,
                                          model=model, expected_digest=expected_digest,
                                          accept=accept), sort_keys=True).encode())
        core.review(core.owner, task, attempt, receipt, criteria_ref="ollama_pull_v1",
                    evidence_hash=evidence, accept=accept)
        return core.status(core.owner, task)

    def _absent(self, model, expected_digest):
        """A different tag for the same bytes still counts as resident."""
        live = self._request_json("GET", "/api/ps")
        if "error" in live or type(live.get("models")) is not list:
            raise UnconfirmedVersion("unverified residency")
        seen = set()
        found = False
        for row in live["models"]:
            if type(row) is not dict:
                raise UnconfirmedVersion("invalid runner")
            key = catalog_key(row.get("name"))
            pin = catalog_digest(row.get("digest"))
            if (not pin or not key or key in seen or key != catalog_key(row.get("model", row["name"]))
                    or engine_counter(row.get("size_vram")) is None or not local_metadata(row)):
                raise UnconfirmedVersion("ambiguous runner")
            if key == catalog_key(model) and pin != expected_digest:
                raise UnconfirmedVersion("resident version differs")
            seen.add(key)
            found |= pin == expected_digest
        return not found

    def _check_idle_version(self, model, expected_digest):
        if not self._absent(model, expected_digest):
            raise UnconfirmedVersion("refuse to displace a pre-existing runner")
        # Reading /api/ps can outlive a tag change. Check again before sending text.
        self._verify_model_digest(model, expected_digest)

    def _released(self, model, expected_digest):
        # Ollama may finish generating before it drops the runner. Never resend.
        for delay in (0, 0.1, 0.2, 0.4, 0.8, 1.5):
            if delay:
                sleep(delay)
            if self._absent(model, expected_digest):
                self._verify_model_digest(model, expected_digest)
                return
        raise UnconfirmedVersion("runner still resident")

    def infer_task(self, core, task, *, model, expected_digest, prompt_bytes):
        """Run pinned local Ollama /api/generate under gpu.text.v1 leases, stopping at review."""
        if not isinstance(core, Core) or type(prompt_bytes) is not bytes:
            raise ValueError("invalid inference arguments")
        pin = infer_pin(model, expected_digest)
        _local_key(model)
        prompt = prompt_bytes.decode("utf-8")
        _check_input(core, task, prompt_bytes)
        session = uuid4().hex
        ticket = core.claim_dispatch(task, INFER_NODE, pin, data=prompt_bytes, session=session,
                                     capability="gpu.text.v1",
                                     expected_revision=None)
        if ticket is None:
            return None
        try:
            self._verify_model_digest(model, expected_digest)
            if not core.dispatch_current(ticket, INFER_NODE, pin):
                raise PermissionError("inference no longer authorized")
            self._check_idle_version(model, expected_digest)
            if not core.dispatch_current(ticket, INFER_NODE, pin):
                raise PermissionError("inference no longer authorized")
            resp = self._request_json("POST", "/api/generate", {
                "model": model, "prompt": prompt, "stream": False, "keep_alive": 0,
            })
            if resp.get("model") != model:
                raise UnconfirmedModel("engine returned mismatched model")
            text = resp.get("response")
            if (not local_metadata(resp) or resp.get("done") is not True or resp.get("done_reason", "stop") != "stop"
                    or not isinstance(text, str) or not text.strip()):
                raise IncompleteText("incomplete generation response")
            self._verify_model_digest(model, expected_digest)
            self._released(model, expected_digest)
            output = json.dumps({
                "model": model,
                "digest": expected_digest,
                "response": text,
                "eval_count": engine_counter(resp.get("eval_count")),
            }, sort_keys=True, separators=(",", ":")).encode()
            core.completed(ticket, INFER_NODE, pin, session, ticket.attempt, output)
            return core.status(core.owner, task), output
        except Exception:
            core.lost(ticket)
            raise

    def delete_stopped_model(self, core, task, attempt, *, model, confirmed, exclusive_store=None):
        """A stopped pull alone never proves exclusive ownership of an engine tag.

        The trusted host must hold an exclusive, attempt-owned store throughout
        deletion, including checks for shared or pre-existing assets. No such
        provider is installed by default or exposed via Studio or MCP.
        """
        if not isinstance(core, Core) or confirmed is not True or not callable(exclusive_store):
            raise PermissionError("explicit confirmation and isolated store required")
        identifier(task)
        identifier(attempt)
        rec = core.attempt_record(core.owner, task, attempt)
        if rec["node"] != PULL_NODE or rec["ended"] is None or not rec["stop_source"]:
            raise PermissionError("no stopped pull evidence")
        with exclusive_store(self.host, self.port, task, attempt, model) as expected_digest:
            spec = json.dumps({"model": model, "digest": expected_digest}, sort_keys=True).encode()
            if rec["pin"] != pull_pin(model, expected_digest) or rec["input_hash"] != digest(spec):
                raise PermissionError("wrong cleanup target")

            # An independent inventory registration hashes a different input
            # from a pull, even for the very same local tag and manifest.
            from . import inventory_recovery
            key = _local_key(model)
            explicit = key if ":" in key else key + ":latest"
            protected = {rec["input_hash"]}
            for spelling in {key, explicit}:
                for prefix in ("", "library/", "registry.ollama.ai/library/"):
                    raw = json.dumps(dict(model=prefix + spelling, digest=expected_digest), sort_keys=True).encode()
                    protected.add(digest(raw))
            try:
                local_tag = inventory_recovery.exact_tag(explicit)
            except ValueError:
                # This name cannot be registered by the exact-tag API.
                pass
            else:
                protected.add(digest(inventory_recovery._observation(local_tag, expected_digest)))

            def guard(db):
                installation._cleanup_evidence(core, db, task, attempt, PULL_NODE, rec["pin"])
                if db.execute("""SELECT 1 FROM leases WHERE released IS NULL
                                 AND resource IN ('gpu:0','engine:ollama') LIMIT 1""").fetchone():
                    raise PermissionError("cleanup refused")
                # Recovery tasks refer to the prior attempt, not the tag itself.
                # A separate attempt for the same input may also have a live recovery.
                previous = {r[0] for target in protected for r in db.execute(
                    "SELECT id FROM attempts WHERE node=? AND input_hash=?", (PULL_NODE, target))}
                for other in db.execute("""SELECT spec FROM tasks WHERE id!=?
                                          AND state NOT IN ('failed','cancelled')""", (task,)):
                    request = json.loads(other[0])
                    if request["capability"] == installation.CAPABILITY and (
                            request["input_hash"] in protected or request["input_ref"] in previous):
                        raise PermissionError("another installation or recovery references this model")

            with inspection.readonly(core.path) as db:
                guard(db)
            if not self._absent(model, expected_digest):
                raise UnconfirmedVersion("cleanup target still resident")
            self._verify_model_digest(model, expected_digest, exclusive=True)
            # Persist intent before dispatch. If the process dies, neither a
            # missing response nor a new caller may send this DELETE again.
            with core._transaction() as db:
                db.row_factory = sqlite3.Row
                guard(db)
                if inspection.cleanup_pending(db) or db.execute(
                        "SELECT 1 FROM events WHERE kind='ollama_cleanup_requested' AND attempt=?",
                        (attempt,)).fetchone():
                    raise PermissionError("cleanup pending or already requested")
                _record_cleanup(db, task, attempt, rec["pin"], "requested")
            with core._transaction() as db:
                db.row_factory = sqlite3.Row
                guard(db)
                if inspection.cleanup_pending(db) != (task, attempt):
                    raise PermissionError("cleanup changed")
                result = self._request_json("DELETE", "/api/delete", {"name": model})
                if result or self._cleanup_present(model, expected_digest):
                    raise ValueError("cleanup not confirmed")
                _record_cleanup(db, task, attempt, rec["pin"], "absent")
        return {"deleted": True, "model": model, "task": task, "attempt": attempt}

    def _cleanup_present(self, model, expected_digest):
        """Residency probes can block. Never settle from an obsolete tag observation."""
        def present():
            return self._verify_model_digest(model, expected_digest, allow_absent=True, exclusive=True)

        before = present()
        if not self._absent(model, expected_digest):
            raise UnconfirmedVersion("cleanup release unconfirmed")
        if before != present():
            raise UnconfirmedVersion("inventory changed during cleanup verification")
        return before

    def reconcile_cleanup(self, core, task, attempt, *, model, confirmed_stopped, exclusive_store):
        """Host attests the previous operation stopped. Only inspect the exact tag, never retry."""
        if not isinstance(core, Core) or confirmed_stopped is not True or not callable(exclusive_store):
            raise PermissionError("verified stop and isolated store required")
        identifier(task)
        identifier(attempt)
        with exclusive_store(self.host, self.port, task, attempt, model) as expected_digest:
            pin = pull_pin(model, expected_digest)
            with core._transaction() as db:
                db.row_factory = sqlite3.Row
                if inspection.cleanup_pending(db) != (task, attempt):
                    raise PermissionError("no matching pending cleanup")
                installation._cleanup_evidence(core, db, task, attempt, PULL_NODE, pin)
                present = self._cleanup_present(model, expected_digest)
                _record_cleanup(db, task, attempt, pin, "retained" if present else "absent")
        return {"present": present, "model": model, "task": task, "attempt": attempt}

    def chat(self, model, expected_digest, messages, *, before_send):
        """Caller owns the existing turn lease. Never perform a second claim."""
        from .pull_permission import exact_tag
        check_hash(expected_digest)
        tag = exact_tag(model) if ":" in model else identifier(model) + ":latest"

        self._verify_model_digest(tag, expected_digest)
        self._check_idle_version(tag, expected_digest)
        before_send()
        response = self._request_json("POST", "/api/chat", {
            "model": tag, "messages": messages, "stream": False, "keep_alive": 0,
        })
        message = response.get("message")
        if (response.get("model") != tag or response.get("done") is not True or not local_metadata(response)
                or response.get("done_reason", "stop") != "stop" or type(message) is not dict
                or message.get("role") != "assistant" or message.get("tool_calls")
                or type(message.get("content")) is not str or not message["content"].strip()):
            raise IncompleteText("incomplete chat receipt")
        self._verify_model_digest(tag, expected_digest)
        self._released(tag, expected_digest)
        from ..performance import engine_response
        engine_response(response)
        return message["content"]
