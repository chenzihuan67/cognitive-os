"""User-invoked fixed experiment only. No keys, credential files or remote prompts."""

import hashlib
import json
import os
import re
import time
from pathlib import Path

from .home_setup import AG_HASH
from .local import require
from .pair import read, unique
from .providers import environment, invoke
from .usage import (
    InvalidReport,
    UnsupportedReport,
    clean,
    decode_meter,
    structured_meter,
    text_meter,
)

MODEL = "gemini-4-neon-high"
CODES = {
    "identity",
    "credits",
    "profile",
    "meter",
    "usage_read",
    "usage_table",
    "usage_conflict",
    "plan",
    "reserve",
    "cli",
    "sdk",
    "receipt",
    "interrupted",
    "complete",
    "reset",
    "unknown",
}


PROFILE_CODES = (
    "profile_env",
    "profile_settings",
    "profile_permissions",
    "profile_custom",
    "profile_mcp",
)


class Hold(Exception):
    def __init__(self, code):
        require(code in CODES or code in PROFILE_CODES)
        super().__init__(code)
        self.code = code


def guard(ok, code):
    if not ok:
        raise Hold(code)


def personal_env(home, scratch):
    # The installed CLI keeps its own native login. Do not copy auth between profiles.
    env = environment(home)
    for key in (
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMFILES",
        "PROGRAMDATA",
        "SYSTEMROOT",
        "COMSPEC",
    ):
        if key in os.environ:
            env[key] = os.environ[key]
    env.update(TMP=str(scratch), TEMP=str(scratch), TMPDIR=str(scratch))
    return env


def profile(home, *, detail=False):
    # Never inspect tokens, conversations, browser credentials or key stores.
    def reason(category):
        return "profile_" + category if detail else "profile"

    guard(
        not any(
            v
            and (
                k.upper().startswith(
                    (
                        "GEMINI_",
                        "GOOGLE_",
                        "CLOUDSDK_",
                        "AGY_",
                        "ANTIGRAVITY_",
                        "VERTEX_",
                        "OPENAI_",
                        "ANTHROPIC_",
                    )
                )
                or k.upper().endswith("API_KEY")
            )
            for k, v in os.environ.items()
        ),
        reason("env"),
    )
    gem = home / ".gemini"
    cli = gem / "antigravity-cli"
    cfg = gem / "config"
    settings = cli / "settings.json"
    guard(settings.resolve() == settings, reason("settings"))
    try:
        data = read(settings) if settings.exists() else {}
    except (OSError, ValueError, RecursionError):
        raise Hold(reason("settings")) from None
    guard(type(data) is dict, reason("settings"))
    guard(data.get("useG1Credits", False) is False, "credits")
    guard(
        data.get("modelProvider", "") in ("", "antigravity", "default"),
        reason("settings"),
    )
    guard(
        not any(
            value
            for k, value in data.items()
            if re.search(
                r"api.?key|endpoint|base.?url|vertex|project.?id|overage|pay.?as|enterprise|hooks|^agent$|instruction",
                k,
                re.IGNORECASE,
            )
        ),
        reason("settings"),
    )
    perms = data.get("permissions", {})
    guard(
        type(perms) is dict and not perms.get("allow") and not perms.get("allowAll"),
        reason("permissions"),
    )
    for name in ("AGENTS.md", "GEMINI.md"):
        guard(not (home / name).exists(), reason("custom"))
    for parent in (cfg, cli, gem, home / ".agents"):
        for name in (
            "hooks.json",
            "rules",
            "skills",
            "plugins",
            "workflows",
            "agents",
            "rules.json",
            "skills.json",
            "plugins.json",
            "workflows.json",
            "agents.json",
            "AGENTS.md",
            "GEMINI.md",
            "mcp_config.json",
        ):
            f = parent / name
            if not f.exists() and not f.is_symlink():
                continue
            category = reason("mcp" if name == "mcp_config.json" else "custom")
            guard(not f.is_symlink() and f.resolve() == f, category)
            if name == "mcp_config.json":
                # agy 1.6.4 initializes exactly this file with zero bytes.
                # No other empty or invalid JSON input gets this exception.
                try:
                    guard(f.is_file() and f.stat().st_size <= 1024 * 1024, category)
                    raw = f.read_bytes()
                    if parent == cfg and raw == b"":
                        continue
                    value = json.loads(raw, object_pairs_hook=unique)
                except (OSError, ValueError, RecursionError):
                    raise Hold(category) from None
                guard(value in ({}, {"mcpServers": {}}), category)
            elif f.is_dir():
                guard(not any(f.iterdir()), category)
            elif f.stat().st_size:
                guard(name.endswith(".json") and read(f) in ({}, []), category)


def identity(*sources, native_table=None):
    """Ordinary jobs always require an explicit plan. Echo may verify both groups."""

    def active(obj):
        if type(obj) is dict:
            return {
                k: active(v)
                for k, v in obj.items()
                if v is not False and v is not None and v != ""
            }
        if type(obj) is list:
            return [active(v) for v in obj]
        return obj

    def evidence(source):
        if source.lstrip("\ufeff \r\n\t").startswith("{"):
            try:
                value = json.loads(clean(source), object_pairs_hook=unique)
            except (ValueError, RecursionError):
                raise Hold("usage_conflict") from None
            if type(value) is dict:
                return json.dumps(active(value), ensure_ascii=False)
        return source

    info = clean("\n".join(evidence(s) for s in sources))
    guard(
        not re.search(
            r"workspace|enterprise|pay.as.you.go|business|organization account|api.key|vertex|cloud billing|signed out|not logged|not signed in|gemini team|Google AI (?:Plus|Free)\b|\btrial\b|\bnon.consumer\b",
            info,
            re.IGNORECASE,
        ),
        "identity",
    )
    guard(
        not re.search(
            r'(?:use.?g1.?credits|overages?|use ai credits)["\s:=]*(?:true|on\b|enabled)',
            info,
            re.IGNORECASE,
        ),
        "credits",
    )
    plans = set(re.findall(r"\bgoogle ai (pro|ultra)\b", info.lower()))
    emails = set(re.findall(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", info.lower()))
    guard(
        len(emails) == 1
        and next(iter(emails)).endswith(("@gmail.com", "@googlemail.com")),
        "identity",
    )
    if not plans and native_table is not None:
        # agy 1.6.4 does not always print a plan label. Only the direct echo
        # can use this narrow form. Team plans have pay-as-you-go partner
        # models, not both included partner windows. Require a native login
        # identifying the same personal user independently of the quota table.
        guard(len(sources) == 2 and sources[1] == native_table, "identity")
        guard(
            re.fullmatch(
                r"(?:Logged in as|Signed in as|Authenticated as)\s+"
                + re.escape(next(iter(emails)))
                + r"\.?",
                clean(sources[0]),
                re.IGNORECASE,
            ),
            "identity",
        )
        rows = [
            " ".join(x.split()) for x in clean(native_table).splitlines() if x.strip()
        ]
        guard(len(rows) == 5 and rows[0] == "Quota:", "plan")
        for group in ("Gemini Models", "Claude and GPT models"):
            lines = [x for x in rows[1:] if x.startswith(group + " ")]
            guard(len(lines) == 2, "plan")
            try:
                text_meter(
                    "Quota:\n"
                    + "\n".join("Gemini Models" + x[len(group) :] for x in lines)
                )
            except ValueError:
                raise Hold("plan") from None
    else:
        guard(len(plans) == 1, "plan")
    return next(iter(emails))


def quota(raw, login, display=""):
    """Validate a structured native usage report and account independently."""
    try:
        snapshot = structured_meter(raw)
    except ValueError:
        raise Hold("meter") from None
    return identity(login, json.dumps(raw, ensure_ascii=False), display), snapshot


def available(snapshot, now=None):
    now = time.time() if now is None else now
    for key in ("5h", "weekly"):
        guard(snapshot[key] >= 20, "reserve")
        guard(
            snapshot[key + "_reset"] > now + 180
            or (snapshot[key] == 100 and snapshot[key + "_reset"] == 0),
            "reset",
        )


def check_binary(exe):
    guard(exe and Path(exe).is_file(), "cli")
    with open(exe, "rb") as f:
        guard(hashlib.file_digest(f, "sha512").hexdigest() == AG_HASH, "cli")


class Account:
    def __init__(self, exe, home, temp):
        self.exe = exe
        self.home = home
        self.temp = temp
        self.env = personal_env(home, temp)
        self.identity = None

    def query(self, *args):
        state, out, err = invoke(
            [self.exe, *args], b"", self.temp, self.env, 35, lambda: False
        )
        guard(state == "ok", "identity" if args[0] == "login" else "usage_read")
        if "--json" in args:
            guard(not (out.strip() and err.strip()), "usage_conflict")
            return out if out.strip() else err
        return out + "\n" + err

    def snapshot(self):
        try:
            profile(self.home)
        except (OSError, ValueError, AttributeError, TypeError, KeyError, IndexError):
            raise Hold("profile") from None
        check_binary(self.exe)
        login = self.query("login", "--status")
        structured = ""
        try:
            structured = self.query("usage", "--json")
            snapshot = decode_meter(structured)
        except (UnsupportedReport, Hold) as exc:
            # Only retry the account display. Never run a prompt as a fallback.
            if isinstance(exc, Hold) and exc.code != "usage_read":
                raise
            display = self.query("usage")
            try:
                snapshot = text_meter(display)
            except ValueError:
                raise Hold("usage_table") from None
            email = identity(login, structured, display)
        except InvalidReport:
            raise Hold("usage_conflict") from None
        else:
            email = identity(login, structured)
        guard(self.identity in (None, email), "identity")
        self.identity = email
        return snapshot
