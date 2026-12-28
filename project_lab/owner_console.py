"""Local owner controls for one explicitly selected, isolated Studio project.

The trusted caller supplies a public review grant. The standalone demo only
creates synthetic media. No server, file selector, report export or adoption.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
from time import time
import os
import sys

from media_lab.portable import number, require
from . import coverage, studio_project, studio_review

_TITLES = {
    "ordered_frames": "指定两段的索引帧间隔",
    "duration": "片段内完整帧时长",
    "cues": "片段时标",
    "reel_cues": "连续片段时标",
    "sound": "两种切分的声音峰值",
    "paired": "双编码器试学",
}
_COLUMNS = {
    "covered_ns_floor": "完整覆盖下界 (ns)",
    "unrepresented_ns_ceil": "未覆盖上界 (ns)",
    "indexed_cues": "区间内时标",
    "frame_covered_cues": "画面覆盖的时标",
    "partial_frame_cues": "仅部分覆盖的时标",
    "unobserved_cues": "与获准整帧无交集的时标",
    "interior_gap_cues": "其中落在同一区间两帧之间空缺的时标",
    "items_with_match": "命中素材",
    "items_without_match": "有索引但未命中",
    "items_without_rows": "无索引记录",
    "peaks": "峰值",
    "changed": "分类改变",
}


def _lesson_line(title, correct, wrong, held, answered, cases):
    """An all-held evaluation cannot establish the quality of answers."""
    require(all(number(x) for x in (correct, wrong, held, answered, cases)))
    require(
        0 < cases <= 32 and correct + wrong == answered and held + answered == cases
    )
    note = " · 已答正确率无法计算" if not answered else ""
    return f"{title}   {correct} / {wrong} / {held}   作答 {answered}/{cases}{note}"


def _lesson_rows(spec, totals):
    modes = (("regular", "普通"), ("strict", "严格"))
    phases = (("before", "前"), ("after", "后"))
    withheld, errors = studio_review._trial_counts(spec, totals)
    removals = spec.get("check_removals", False)
    returns = spec.get("check_withheld_errors", False)
    additions = spec.get("additions")
    rows = ["试学前后   正确 / 错误 / 暂缓   ·   仅限本组题，不能推及其他来源"]
    for mode, title in modes:
        for phase, tag in phases:
            stem = f"{mode}_{phase}_"
            wrong = totals[stem + "wrong"] + totals[stem + "novel_wrong"]
            held = totals[stem + "held"] + totals[stem + "novel_held"]
            rows.append(
                _lesson_line(
                    title + tag,
                    totals[stem + "correct"],
                    wrong,
                    held,
                    totals[stem + "answered"],
                    totals["cases"],
                )
            )
    # paired() checks per question that strict can only withhold or
    # retain a regular answer. This is not the before/after overlap.
    shared = totals["strict_after_wrong"] + totals["strict_after_novel_wrong"]
    if shared:
        rows.append(f"增补后有 {shared} 题，两个编码器同答，普通和严格规则都答错。")
    rows.append("改用严格后额外暂缓   原本正确 / 原本错误")
    for phase, tag in phases:
        costs = withheld[phase]
        note = ""
        if costs["correct"] and not costs["wrong"]:
            note = f" · 严格规则少答 {costs['correct']} 题，错误数未减少"
        rows.append(f"增补{tag}   {costs['correct']} / {costs['wrong']}{note}")
    rows.append("增补后   仍错 / 已纠正 / 错转暂缓 / 新错")
    for mode, title in modes:
        row = errors[mode]
        rows.append(
            f"{title}   {row['still_wrong']} / {row['corrected']} / {row['wrong_to_held']} / {row['new_errors']}"
        )
    scope = " · 不含试撤" if removals or returns else ""
    if additions and not returns and withheld["after"]["wrong"]:
        scope += " · 未核对移除样例后是否再错"
    rows.append(f"增补前后出现退步的题数（去重）   {totals['harmed_cases']}{scope}")
    if removals:
        # _lost_gains counts unique cases across omissions. A case that
        # both errs and abstains in different trials belongs to 'wrong'.
        counts = []
        for mode, title in modes:
            gained = totals[mode + "_gained"]
            lost = totals[mode + "_fragile_gain"]
            wrong = totals[mode + "_gain_lost_to_wrong"]
            counts.append(f"{title} {gained}/{wrong}/{lost - wrong}")
        if any(totals[m + "_gained"] for m, _ in modes):
            rows.append(
                "逐一试撤样例（只看新增答对） 总数/曾转错/仅暂缓 " + "   ".join(counts)
            )
        else:
            rows.append(
                "撤例复核 · 没有新增答对的题" + ("" if returns else "，其他题未统计")
            )
    if returns:
        eligible = withheld["after"]["wrong"]
        if not eligible:
            rows.append("严格规则没有额外暂缓错题，无法检验复现。")
            rows.append("出现这类错答的撤法   不适用")
        else:
            detail = (
                f"试撤后曾答错 {totals['returned_errors']} 题（去重）"
                if totals["returned_errors"]
                else "本次未复现"
            )
            rows.append(f"严格规则额外暂缓的 {eligible} 道错题中，{detail}")
            rows.append(
                f"出现这类错答的撤法   {totals['affected_omissions']}/{len(additions)}"
            )
    return rows


def _summary(spec, preview):
    """Require the exact projection. Never interpolate untrusted report text."""
    totals = preview["totals"]
    require(preview["committed"] is False and type(totals) is dict)
    require(all(number(x) for x in totals.values()))
    kind = spec["kind"]
    if kind == "paired":
        return _lesson_rows(spec, totals)
    if kind == "ordered_frames":
        studio_review._order_counts(spec, totals)
        if not totals["both_windows"]:
            return ["至少有一段缺少完整帧，暂缓判断。"]
        return [
            "两段各有至少一个完整索引帧",
            "存在间隔不超过上限的帧对"
            if totals["within_gap"]
            else "已索引帧对均超过间隔上限",
            "仅核对画面覆盖，不判定动作。",
        ]
    extra = []
    if kind in ("cues", "reel_cues"):
        studio_review._cue_counts(spec, totals, preview.get("active_items"))
        if spec["compare_frames"]:
            if spec.get("allow_interior_gaps") and totals["interior_gap_cues"]:
                extra.append("空缺两侧有画面，不能据此推断画面中事件的先后。")
            if totals["indexed_cues"] > totals["frame_covered_cues"]:
                extra.append("部分时标缺少连续画面支持，暂缓判断。")
        if not totals["indexed_cues"]:
            extra.append("零命中不能证明没有语音或字幕。")
    elif kind == "duration":
        studio_review._duration_bounds(spec, totals)
    else:
        from .sound_windows import validate_counts

        require(kind == "sound")
        validate_counts(totals)
        extra.append("只比较两种切分下的峰值分类，不能判断动作先后。")
    return [
        f"{title}   {totals[key]}" for key, title in _COLUMNS.items() if key in totals
    ] + extra


def _open_project(app, project):
    from cognitive_os.studio import Studio

    require(isinstance(app, Studio) and type(project) is str)
    with app.transaction(False) as db:
        require(
            db.execute(
                "SELECT 1 FROM projects WHERE id=? AND closed=0", (project,)
            ).fetchone()
            is not None
        )


class _Selection:
    """A browser can signal presence, never start computation or accept."""

    def __init__(self, project, deadline):
        from secrets import token_urlsafe

        self.project = project
        self.deadline = deadline
        self.offer = token_urlsafe()
        self.handle = token_urlsafe()
        self.ready = Event()
        self.slot = None
        self._lock = Lock()
        self._closed = False
        self._until = None

    def _expired(self):
        from time import monotonic

        if self._until is not None and monotonic() >= self._until:
            self._closed = True
        if self.deadline.clock.now() >= self.deadline.end:
            self._closed = True
        return self._closed

    def is_set(self):
        with self._lock:
            return self._expired()

    def set(self):
        with self._lock:
            self._closed = True
            self.ready.set()

    def signal(self, action, args):
        from time import monotonic

        with self._lock:
            if self._expired() or self.slot is None:
                return None
            invitation = {"project": self.project, "offer": self.offer, "slot": self.slot}
            if action == "snapshot":
                return invitation if self._until is None else None
            if action in ("reviewAvailable", "reviewOpen"):
                matches = (
                    self._until is None
                    and type(args) is dict
                    and type(args.get("slot")) is int
                    and args == invitation
                )
                if action == "reviewAvailable":
                    return matches
                if matches:
                    self._until = monotonic() + 5
                    return self.handle
            elif self._until is not None and args == {"handle": self.handle}:
                if action == "reviewLeave":
                    self._closed = True
                elif action == "reviewHere":
                    self._until = monotonic() + 5
                else:
                    return None
                self.ready.set()
                return True
            return None


class ProjectDesk:
    """One selection per local Studio. Slots only exist in this owner process."""

    def __init__(self, app):
        self._app = app
        self._lock = Lock()
        self._display = Lock()
        self._slots = {}
        self._current = None

    def close(self):
        """Invalidate even an unused launch action. Never close the host project."""
        with self._lock:
            if self._current is not None:
                self._current.set()
            self._current = None

    @staticmethod
    def label_receipts(tasks):
        """Presentation only. Matching the constant never proves a decision."""
        import json
        from media_lab.portable import digest

        marker = digest(studio_project._MARKER)
        for task in tasks:
            spec = json.loads(task["spec"])
            if (
                spec.get("kind") == "report"
                and spec.get("name") == "owner review"
                and spec.get("lane") == "cpu"
                and spec.get("input_hash") == marker
            ):
                task["local_receipt"] = True

    def reserve_slot(self, project):
        _open_project(self._app, project)
        with self._lock:
            return self._slots.setdefault(project, len(self._slots) + 1)

    def signal(self, action, args):
        with self._lock:
            if isinstance(self._current, _Selection) and self._current.slot is not None:
                return self._current.signal(action, args)
        return None

    def follow(self, project, owner, grant, *, screen=None):
        deadline = coverage._Expiry(
            coverage._owner_clock(owner._view), grant["expires"]
        )
        request = _Selection(project, deadline)
        try:
            _, show = self.select(project, owner, grant, request=request)
            while not request.ready.wait(0.25):
                if request.is_set():
                    return "unavailable"
                _open_project(self._app, project)
                if request.is_set():
                    return "unavailable"
                # Recheck the original owner revision and retirement generation
                # while waiting, even when the page never replies.
                request.pending._view.current()
            return show(screen=screen)
        finally:
            request.set()
            with self._lock:
                if self._current is request:
                    self._current = None

    def select(self, project, owner, grant, *, request=None):
        """Return (local project number, single-use open action).

        Switching projects invalidates the original selection even if the new
        request fails, or the owner immediately switches back to the first.
        """
        ended = Event() if request is None else request
        with self._lock:
            if self._current is not None:
                self._current.set()
            self._current = ended

        _open_project(self._app, project)
        plan = studio_review.prepare(owner, grant)
        if request is not None:
            request.pending = studio_review._Pending(plan)
        clock = coverage._owner_clock(owner._view)
        coverage._Expiry(clock, plan["grant"]["expires"]).check()
        with self._lock:
            require(not ended.is_set())
            slot = self._slots.setdefault(project, len(self._slots) + 1)
            if request is not None:
                require(request.project == project)
                request.slot = slot

        def show(*, screen=None):
            # A delayed callback must never clear another project's screen.
            if not self._display.acquire(blocking=False):
                return "busy"
            try:
                if ended.is_set():
                    return "closed"
                pending = studio_review._Pending(plan)
                pending._view._event_clock = clock
                return _present(
                    self._app, project, pending, plan["grant"], screen, ended, slot
                )
            except Exception:
                return "unavailable"
            finally:
                ended.set()
                self._display.release()

        return slot, show


def _operate(app, project, owner, grant, screen, closed, slot):
    plan = studio_review.prepare(owner, grant)
    spec = plan["grant"]
    pending = studio_review._Pending(plan)
    clock = coverage._owner_clock(owner._view)
    pending._view._event_clock = clock
    deadline = coverage._Expiry(clock, spec["expires"])
    header = ["Cognitive OS   ·   本地所有者复核", _TITLES[spec["kind"]]]
    if slot is not None:
        header.insert(1, f"本次工作室项目 {slot}")
    scope = "整片访问已授权" if spec["allow_full_decode"] else "仅授权片段的索引"
    if spec["kind"] == "ordered_frames":
        scope += f" · 间隔上限 {spec['gap_ms']} ms"
    if spec["kind"] in ("cues", "reel_cues"):
        scope += " · " + ("字幕" if spec["channel"] == "subtitle" else "转写")
        if spec["compare_frames"]:
            scope += " · 可对照画面"
        if spec.get("allow_frame_breakdown"):
            scope += " · 可区分部分覆盖与无交集"
        if spec.get("allow_interior_gaps"):
            scope += " · 可查区间内缺帧"
        if spec.get("allow_channel_presence"):
            scope += " · 可查频道索引状态"
    if "windows" in spec:
        scope += f" · {len(spec['windows'])} 个区间"
    if spec.get("check_removals"):
        scope += " · 含撤例复核"
    if spec.get("check_withheld_errors"):
        scope += " · 试撤后错答复现"
    deadline.check()
    if closed.is_set():
        return "closed"
    _open_project(app, project)
    pending._view.current()
    deadline.check()
    if closed.is_set():
        return "closed"
    header.append(scope)
    if spec["kind"] in ("cues", "reel_cues"):
        header.append("仅计完整落在同一授权区间内的时标，跨界不计。")
    screen.show(header + ["S 开始   Q 关闭"])
    while True:
        key = screen.read()
        if closed.is_set() or key in ("q", "c"):
            return "closed"
        deadline.check()
        _open_project(app, project)
        pending._view.current()
        deadline.check()
        if closed.is_set():
            return "closed"
        if key == "s":
            break

    # One worker and one screen per request. The worker never touches the
    # terminal. Waking it without an explicit acceptance cannot approve a job.
    ready, decided = Event(), Event()
    display = []
    accepted = False

    def choose(preview, live):
        display.extend((_summary(spec, preview), live))
        ready.set()
        while not decided.wait(0.25):
            live()
        return accepted and not closed.is_set()

    screen.show(header + ["正在核对授权与统计…", "C 取消   Q 关闭"])
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = None
        stop = None
        try:
            job = pool.submit(
                studio_project._review,
                app,
                project,
                pending,
                spec,
                choose=choose,
                cancelled=closed.is_set,
            )
            visible = False
            while not job.done():
                if closed.is_set():
                    stop = "closed"
                    break
                deadline.check()
                if ready.is_set() and not visible:
                    lines, live = display
                    live()
                    prompt = (
                        header
                        + lines
                        + [
                            "仅确认报告，不写入记忆。",
                            "A 确认   D 拒绝   C 取消   Q 关闭",
                        ]
                    )
                    if isinstance(screen, _Screen):
                        screen.show(prompt, before_print=live)
                    else:
                        screen.show(prompt)
                    # The display may have yielded during rendering. Never
                    # start a new input wait on a now-obsolete projection.
                    live()
                    visible = True
                key = screen.read()
                if closed.is_set() or key in ("c", "q"):
                    stop = "cancelled" if key == "c" else "closed"
                    break
                if visible and key in ("a", "d"):
                    screen.clear()
                    live()
                    accepted = key == "a"
                    decided.set()
                    return job.result()["status"]
                if visible:
                    # An idle read or unrecognized key might span retirement
                    # or withdrawal. Do not wait for worker cleanup with old
                    # rows visible during yet another input poll.
                    live()
        except (EOFError, KeyboardInterrupt):
            if job is None or decided.is_set():
                return "unavailable"
            stop = "closed"
        finally:
            closed.set()
            decided.set()
            screen.clear()
        # A cancellation is confirmed only after the worker's finally block
        # has run. An error discarding the marker must not look successful.
        try:
            result = job.result()["status"]
        except studio_project._Stopped:
            require(stop is not None)
            return stop
        require(result == "declined" and stop is not None)
        return stop


def choose_project(app, choices):
    """One private launcher session, ordered only by the local host."""
    from datetime import datetime, timezone

    require(type(choices) in (list, tuple) and 1 <= len(choices) <= 9)
    rows = [
        "本地所有者复核 · 按编号选项目，Q 退出",
        "本次工作室项目 · 用途 · 授权截止 UTC",
    ]
    pending = {}
    projects = set()
    for slot, (project, owner, grant) in enumerate(tuple(choices), 1):
        require(app._owner_desk.reserve_slot(project) == slot)
        require(project not in projects, "duplicate project")
        projects.add(project)
        plan = studio_review.prepare(owner, grant)
        spec = plan["grant"]
        clock = coverage._owner_clock(owner._view)
        expiry = coverage._Expiry(clock, spec["expires"])
        end = datetime.fromtimestamp(spec["expires"], timezone.utc)
        scope = "整片" if spec["allow_full_decode"] else "索引"
        rows.append(
            f"{slot} · {_TITLES[spec['kind']]} · {scope} · {end:%Y-%m-%d %H:%M:%S}"
        )
        pending[str(slot)] = (project, plan, expiry)

    with _terminal() as screen:
        try:
            screen.show(rows)
            while True:
                key = screen.read()
                if key in ("q", "c"):
                    return "closed"
                if key in pending:
                    project, plan, expiry = pending[key]
                    expiry.check()
                    # Validate the original binding before registering the choice.
                    owner = studio_review._Pending(plan)
                    owner._view._event_clock = expiry.clock
                    _, show = app.select_owner_review(project, owner, plan["grant"])
                    return show(screen=screen)
                if not any(
                    deadline.clock.now() < deadline.end
                    for _, _, deadline in pending.values()
                ):
                    return "unavailable"
        finally:
            screen.clear()


def present(app, project, owner, grant, *, screen=None):
    """Return status only. Custom trusted local displays must poll briefly,
    clear on close, and discard buffered decisions on each new view.
    """
    return _present(app, project, owner, grant, screen, Event(), None)


def _present(app, project, owner, grant, screen, closed, slot):
    try:
        if screen is None:
            with _terminal() as local:
                return _operate(app, project, owner, grant, local, closed, slot)
        try:
            return _operate(app, project, owner, grant, screen, closed, slot)
        finally:
            screen.clear()
    except (EOFError, KeyboardInterrupt):
        return "closed"
    except Exception:
        return "unavailable"


def _foreground():
    # A controlling terminal's foreground process group is a job-control
    # signal only. It cannot establish who is watching the display.
    if os.tcgetpgrp(sys.stdin.fileno()) != os.getpgrp():
        raise EOFError


def _terminal_size():
    return os.get_terminal_size(sys.stdout.fileno())


def _fits(lines, size):
    """Allow wrapping of our fixed labels and digits, leaving a final newline."""
    from unicodedata import east_asian_width

    columns, height = size
    if columns < 2 or height <= len(lines):
        return False
    rows = len(lines) + 1
    for line in lines:
        used = 0
        for char in line:
            width = 2 if east_asian_width(char) in "WFA" else 1
            if used + width > columns:
                rows += 1
                used = 0
            used += width
    return rows <= height


class _Screen:
    _shown_size = None

    def _check_size(self):
        if self._shown_size is not None and _terminal_size() != self._shown_size:
            # A resize can scroll away the scope or an entire report row.
            # Close instead of applying a key to a different projection.
            raise EOFError

    def clear(self):
        _foreground()
        self._shown_size = None
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()

    def show(self, lines, *, before_print=None):
        self.clear()
        # Discard premature approval, but never swallow a pending close.
        # A busy input stream must not hold the preview past its deadline.
        for _ in range(16):
            key = self.read(timeout=0)
            if key is None and before_print is not None:
                # The guard can block on the host while the screen is blank.
                # Discard keys typed during it and revalidate before rendering.
                before_print()
                key = self.read(timeout=0)
            if key is None:
                break
            if key in ("c", "q"):
                raise EOFError
        else:
            raise EOFError
        _foreground()
        size = _terminal_size()
        if not _fits(lines, size):
            raise EOFError
        self._shown_size = size
        print("\n".join(lines), flush=True)
        self._check_size()

    def read(self, timeout=0.25):
        import select

        _foreground()
        self._check_size()
        ready = select.select([sys.stdin], [], [], timeout)[0]
        _foreground()
        self._check_size()
        if not ready:
            return None
        key = os.read(sys.stdin.fileno(), 4096).lower()
        _foreground()
        self._check_size()
        # An arrow or bracketed paste can arrive over several reads. Close
        # at the prefix so a trailing A can never confirm the current report.
        if not key or any(k in key for k in (b"\x04", b"\x1b", b"\x9b", b"\x8f")):
            raise EOFError
        for signal in (b"q", b"c"):
            if signal in key:
                return signal.decode("ascii")
        return key.decode("ascii", "ignore") if len(key) == 1 else ""


def _restore_terminal(fd, identity, active, old):
    """Undo our own cbreak mode only. Never drain a successor's input."""
    import signal
    import termios

    if not os.path.samestat(identity, os.fstat(fd)) or termios.tcgetattr(fd) != active:
        return
    foreground = os.tcgetpgrp(fd) == os.getpgrp()
    # Do not clear someone else's display. A terminal that is no longer
    # ours may retain the last frame until its new owner redraws it.
    try:
        if foreground and os.path.samestat(identity, os.fstat(sys.stdout.fileno())):
            print("\033[2J\033[H\033[?25h\033[?1049l", end="", flush=True)
    finally:
        # On a background PTY even restoring the previous mode can send
        # SIGTTOU or fail with EIO. Scope the mask to this thread and call.
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTTOU})
        try:
            if (
                os.path.samestat(identity, os.fstat(fd))
                and termios.tcgetattr(fd) == active
            ):
                still_front = foreground and os.tcgetpgrp(fd) == os.getpgrp()
                when = termios.TCSAFLUSH if still_front else termios.TCSANOW
                termios.tcsetattr(fd, when, old)
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, mask)


@contextmanager
def _terminal():
    import termios
    import tty

    require(
        sys.stdin.isatty()
        and sys.stdout.isatty()
        and os.environ.get("TERM") not in (None, "", "dumb")
    )
    fd = sys.stdin.fileno()
    require(os.ttyname(fd) == os.ttyname(sys.stdout.fileno()))
    _foreground()
    identity = os.fstat(fd)
    old = termios.tcgetattr(fd)
    tty.setcbreak(fd)
    active = termios.tcgetattr(fd)
    try:
        _foreground()
        print("\033[?1049h\033[?25l", end="", flush=True)
        yield _Screen()
    finally:
        _restore_terminal(fd, identity, active, old)


def demo(*, menu=False):
    from contextlib import nullcontext
    from PIL import Image
    from cognitive_os.studio import Studio
    from cognitive_os.studio_server import dispatch
    from init_instance import initialize
    from media_lab import pilot_fixtures as sample
    from .project import Project, create, head

    with nullcontext() if menu else _terminal() as screen, TemporaryDirectory() as name:
        folder = Path(name).resolve()
        config = initialize(folder / "studio")
        app = Studio(config)
        project = dispatch(app, "project", dict(title="Demo"))
        root = folder / "media"
        movie, caption = folder / "test.mp4", folder / "test.srt"
        sample.movie(
            movie,
            [Image.new("RGB", (96, 64), rgb) for rgb in (sample.RED, sample.BLUE) * 8],
        )
        sample.srt(caption, 250, 500, "Example")
        key = Project(root, create(root)).add([movie, caption], "public")
        grant = dict(
            scope="public",
            kind="cues",
            channel="subtitle",
            compare_frames=True,
            allow_full_decode=False,
            separate_windows=True,
            windows=[[key, 0, 1, 1]],
            expires=int(time()) + 120,
        )
        owner = Project(root, head(root))
        if menu:
            from cognitive_os.studio_launch import review_projects

            second = dispatch(app, "project", dict(title="Demo"))
            return review_projects(
                config,
                [
                    (project, owner, grant),
                    (second, owner, dict(grant, compare_frames=False)),
                ],
            )
        return present(app, project, owner, grant, screen=screen)


if __name__ == "__main__":
    try:
        require(sys.argv[1:] in ([], ["--menu"]))
        status = demo(menu=bool(sys.argv[1:]))
    except (Exception, KeyboardInterrupt):
        status = "unavailable"
    if sys.stdin.isatty() and sys.stdout.isatty() and hasattr(os, "tcgetpgrp"):
        try:
            _foreground()
        except (EOFError, OSError):
            raise SystemExit(2)
    print(
        {
            "report_accepted": "已确认报告",
            "declined": "已拒绝",
            "cancelled": "已取消",
            "closed": "已关闭",
            "unavailable": "无法复核，请检查本地终端、依赖或授权",
        }[status]
    )
    raise SystemExit(2 if status == "unavailable" else 0)
