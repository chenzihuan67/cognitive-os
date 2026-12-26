"""User-invoked fixed experiment only. No keys, credential files or remote prompts."""

import hashlib
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

from .home_setup import AG_HASH
from .local import require
from .pair import read, unique
from .providers import environment, invoke

MODEL = "gemini-4-neon-high"
DENY = [
    f"{k}(*)"
    for k in (
        "command",
        "read_file",
        "write_file",
        "read_url",
        "execute_url",
        "download_url",
    )
]
CODES = {
    "identity",
    "credits",
    "profile",
    "meter",
    "reserve",
    "cli",
    "sdk",
    "receipt",
    "interrupted",
    "complete",
    "reset",
    "unknown",
}


class Hold(Exception):
    def __init__(self, code):
        require(code in CODES)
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


def profile(home):
    # Never inspect tokens, conversations, browser credentials or key stores.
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
        "profile",
    )
    gem = home / ".gemini"
    cli = gem / "antigravity-cli"
    cfg = gem / "config"
    settings = cli / "settings.json"
    guard(settings.resolve() == settings, "profile")
    data = read(settings) if settings.exists() else {}
    guard(type(data) is dict, "profile")
    guard(data.get("useG1Credits", False) is False, "credits")
    guard(data.get("modelProvider", "") in ("", "antigravity", "default"), "profile")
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
        "profile",
    )
    perms = data.get("permissions", {})
    guard(
        type(perms) is dict and not perms.get("allow") and not perms.get("allowAll"),
        "profile",
    )
    for name in ("AGENTS.md", "GEMINI.md"):
        guard(not (home / name).exists(), "profile")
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
            if not f.exists():
                continue
            guard(f.resolve() == f, "profile")
            if f.is_dir():
                guard(not any(f.iterdir()), "profile")
            elif name == "mcp_config.json":
                guard(read(f) in ({}, {"mcpServers": {}}), "profile")
            elif f.stat().st_size:
                guard(name.endswith(".json") and read(f) in ({}, []), "profile")


def quota(raw, login, display=""):
    """Only accept observed consumer-plan labels, both current Gemini buckets."""
    guard(
        raw.get("status") == "SUCCESS"
        and not raw.get("error")
        and raw.get("command", {}).get("name") == "usage",
        "meter",
    )
    data = raw["command"]["data"]
    if not isinstance(data, dict):
        raise Hold("meter")
    # False/empty flags are common in unified consumer/enterprise schemas.
    active = {k: v for k, v in data.items() if v}
    info = "\n".join(
        (
            login,
            display,
            json.dumps(active, ensure_ascii=False),
            str(raw.get("response", "")),
        )
    )
    info = re.sub(r"\x1b\[[0-9;]*m", "", info)
    guard(
        not re.search(
            r"workspace|enterprise|pay.as.you.go|business|organization account|api.key|vertex|cloud billing|signed out|not logged",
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
    guard(re.search(r"\bGoogle AI (?:Pro|Ultra)\b", info, re.IGNORECASE), "identity")
    emails = set(re.findall(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", info.lower()))
    guard(
        len(emails) == 1
        and next(iter(emails)).endswith(("@gmail.com", "@googlemail.com")),
        "identity",
    )
    groups = [g for g in data["groups"] if g["name"] == "Gemini Models"]
    guard(len(groups) == 1, "meter")
    group = groups[0]
    if group.get("description"):
        guard("Neon" in group["description"], "meter")
    result = {}
    for key in ("5h", "weekly"):
        matches = [b for b in group["buckets"] if b.get("id") == "gemini-" + key]
        guard(len(matches) == 1, "meter")
        b = matches[0]
        frac = b.get("remaining_fraction")
        guard(
            not b.get("disabled")
            and b.get("window", key) == key
            and type(frac) in (float, int)
            and 0 <= frac <= 1,
            "meter",
        )
        reset = datetime.fromisoformat(b["reset_time"])
        guard(reset.tzinfo is not None, "meter")
        result[key] = round(frac * 100, 6)
        result[key + "_reset"] = int(reset.timestamp())
    # Store no account identifier in reports. Recheck continuity in memory only.
    return next(iter(emails)), result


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
        guard(state == "ok", "identity" if args[0] == "login" else "meter")
        return (out or err) if "--json" in args else out + "\n" + err

    def snapshot(self):
        try:
            return self._snapshot()
        except (ValueError, AttributeError, TypeError, KeyError, IndexError):
            raise Hold("meter") from None

    def _snapshot(self):
        profile(self.home)
        check_binary(self.exe)
        login = self.query("login", "--status")
        raw = json.loads(self.query("usage", "--json"), object_pairs_hook=unique)
        try:
            email, snapshot = quota(raw, login)
        except Hold as e:
            if e.code != "identity":
                raise
            email, snapshot = quota(raw, login, self.query("usage"))
        guard(self.identity in (None, email), "identity")
        self.identity = email
        return snapshot
