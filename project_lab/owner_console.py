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
    from .studio_lessons import _OUTCOMES, _EFFECTS, validate_returns

    modes = (("regular", "普通"), ("strict", "严格"))
    phases = (("before", "前"), ("after", "后"))
    removals = spec.get("check_removals", False)
    returns = spec.get("check_withheld_errors", False)
    require(type(removals) is bool and type(returns) is bool)
    allowed = {
        "cases",
        "joint_gained",
        "one_mode_gained",
        "regression_detected",
        "harmed_cases",
    }
    for mode, _ in modes:
        allowed.update(
            f"{mode}_{phase}_{key}"
            for phase, _ in phases
            for key in (*_OUTCOMES, "answered")
        )
        allowed.update(
            f"{mode}_{key}"
            for key in (*_EFFECTS, "wrong_to_held", "regression_detected")
        )
        if removals:
            allowed.update((mode + "_fragile_gain", mode + "_gain_lost_to_wrong"))
    if returns:
        allowed.update(("returned_errors", "affected_omissions"))
    require(set(totals) == allowed and 0 < totals["cases"] <= 32)
    # One question can be wrong under more than one omission.
    require(all(totals[k] <= totals["cases"] for k in allowed - {"affected_omissions"}))
    if removals or returns:
        additions = spec.get("additions")
        require(type(additions) is list and 1 <= len(additions) <= 32)
    withheld = studio_review._withheld(totals)
    errors = studio_review._error_changes(totals)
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
    rows.append(f"出现退步的题数（去重）   {totals['harmed_cases']}")
    if removals:
        # _lost_gains counts unique cases across omissions. A case that
        # both errs and abstains in different trials belongs to 'wrong'.
        counts = []
        for mode, title in modes:
            gained = totals[mode + "_gained"]
            lost = totals[mode + "_fragile_gain"]
            wrong = totals[mode + "_gain_lost_to_wrong"]
            require(wrong <= lost <= gained <= totals[mode + "_after_correct"])
            if len(additions) == 1:
                # Removing the sole example reproduces the baseline.
                require(lost == gained and wrong == errors[mode]["corrected"])
            counts.append(f"{title} {gained}/{wrong}/{lost - wrong}")
        if any(totals[m + "_gained"] for m, _ in modes):
            rows.append(
                "逐一试撤样例（只看新增答对）· 题数/曾转错/仅转暂缓   "
                + "   ".join(counts)
            )
        else:
            rows.append(
                "撤例复核 · 没有新增答对的题" + ("" if returns else "，其他题未统计")
            )
    if returns:
        validate_returns(totals, totals, len(additions))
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
        require(set(totals) == {"both_windows", "within_gap"})
        require(totals["within_gap"] <= totals["both_windows"] <= 1)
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
        keys = {"indexed_cues"}
        if spec["compare_frames"]:
            keys.add("frame_covered_cues")
        if spec.get("allow_frame_breakdown"):
            require(
                spec["allow_frame_breakdown"] is True and spec["compare_frames"] is True
            )
            keys.update(("partial_frame_cues", "unobserved_cues"))
        if spec.get("allow_interior_gaps"):
            require(
                spec["allow_interior_gaps"] is True
                and spec.get("allow_frame_breakdown") is True
            )
            keys.add("interior_gap_cues")
        presence = spec.get("allow_channel_presence", False)
        require(type(presence) is bool)
        categories = ("items_with_match", "items_without_match", "items_without_rows")
        if presence:
            keys.update(categories)
        require(set(totals) == keys)
        if presence:
            active = preview.get("active_items")
            hits = totals["items_with_match"]
            cues = totals["indexed_cues"]
            require(number(active, 1) and sum(totals[k] for k in categories) == active)
            require(hits <= cues and bool(hits) == bool(cues))
        if spec["compare_frames"]:
            require(totals["frame_covered_cues"] <= totals["indexed_cues"])
            if spec.get("allow_frame_breakdown"):
                require(
                    totals["frame_covered_cues"]
                    + totals["partial_frame_cues"]
                    + totals["unobserved_cues"]
                    == totals["indexed_cues"]
                )
            if spec.get("allow_interior_gaps"):
                require(totals["interior_gap_cues"] <= totals["unobserved_cues"])
                if totals["interior_gap_cues"]:
                    extra.append("空缺两侧有画面，不能据此推断画面中事件的先后。")
            if totals["indexed_cues"] > totals["frame_covered_cues"]:
                extra.append("部分时标缺少连续画面支持，暂缓判断。")
        if not totals["indexed_cues"]:
            extra.append("零命中不能证明没有语音或字幕。")
    elif kind == "duration":
        require(
            set(totals)
            == {
                f"{key}_ns_{side}"
                for key in ("covered", "unrepresented")
                for side in ("floor", "ceil")
            }
        )
    else:
        from .sound_windows import KINDS

        require(
            kind == "sound"
            and set(totals)
            == {"peaks", "changed"} | {p + "_" + k for p in ("a", "b") for k in KINDS}
        )
        require(totals["changed"] <= totals["peaks"])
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

    def select(self, project, owner, grant):
        """Return (local project number, single-use open action).

        Switching projects invalidates the original selection even if the new
        request fails, or the owner immediately switches back to the first.
        """
        ended = Event()
        with self._lock:
            if self._current is not None:
                self._current.set()
            self._current = ended

        _open_project(self._app, project)
        plan = studio_review.prepare(owner, grant)
        clock = coverage._owner_clock(owner._view)
        coverage._Expiry(clock, plan["grant"]["expires"]).check()
        with self._lock:
            require(not ended.is_set())
            slot = self._slots.setdefault(project, len(self._slots) + 1)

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
                    screen.show(
                        header
                        + lines
                        + [
                            "仅确认报告，不写入记忆。",
                            "A 确认   D 拒绝   C 取消   Q 关闭",
                        ]
                    )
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


class _Screen:
    def clear(self):
        _foreground()
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()

    def show(self, lines):
        self.clear()
        # Discard premature approval, but never swallow a pending close.
        # A busy input stream must not hold the preview past its deadline.
        for _ in range(16):
            key = self.read(timeout=0)
            if key is None:
                break
            if key in ("c", "q"):
                raise EOFError
        else:
            raise EOFError
        _foreground()
        print("\n".join(lines), flush=True)

    @staticmethod
    def read(timeout=0.25):
        import select

        _foreground()
        ready = select.select([sys.stdin], [], [], timeout)[0]
        _foreground()
        if not ready:
            return None
        key = os.read(sys.stdin.fileno(), 4096).lower()
        _foreground()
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


def demo():
    from PIL import Image
    from cognitive_os.studio import Studio
    from cognitive_os.studio_server import dispatch
    from init_instance import initialize
    from media_lab import pilot_fixtures as sample
    from .project import Project, create, head

    with _terminal() as screen, TemporaryDirectory() as name:
        folder = Path(name).resolve()
        app = Studio(initialize(folder / "studio"))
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
        return present(app, project, Project(root, head(root)), grant, screen=screen)


if __name__ == "__main__":
    try:
        require(len(sys.argv) == 1)
        status = demo()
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
