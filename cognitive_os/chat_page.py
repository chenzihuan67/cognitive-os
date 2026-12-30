"""Private single-turn dialogue workspace and browser UI."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
from html import escape
import json
from pathlib import Path
import re
import sys
from http.client import HTTPException
from tempfile import NamedTemporaryFile
import os

if __package__:
    from .ollama_adapter import generate_text, UnconfirmedModel, IncompleteText, result_notice
    from .ollama_adapter import UnconfirmedVersion, catalog_digest
    from .studio_profiles import legacy_models
    from .model_router import choose_text_model
    from .owner_control import current_policy, read_policy
    from .policy import check_run
else:
    from ollama_adapter import generate_text, UnconfirmedModel, IncompleteText, result_notice
    from ollama_adapter import UnconfirmedVersion, catalog_digest
    from studio_profiles import legacy_models
    from model_router import choose_text_model
    from owner_control import current_policy, read_policy
    from policy import check_run

ID = re.compile(r"[0-9a-f]{32}\Z")
MAX_PROMPT = 2000
RECEIPT_LIMIT = 30


class DialoguePermissionError(ValueError):
    BEFORE_SEND = 48
    AFTER_ROUTING = 49
    AFTER_GENERATION = 50
    notices = {
        BEFORE_SEND: "无法确认原授权，问题未发送给模型。",
        AFTER_ROUTING: "无法确认原授权，问题可能已发给路由模型，未发给回答模型。",
        AFTER_GENERATION: "无法确认原授权，问题已发给回答模型，本次回答未保存。",
    }

    def __init__(self, stage):
        super().__init__("owner policy changed or unavailable")
        self.exit_code = stage


def _queued_policy(folder, request, stage):
    # The absence of an owner policy is also a selection. A new policy
    # must not silently redirect a pending question to a different hub.
    revision = request.get("owner_revision")
    try:
        owner = current_policy(folder, revision)
    except (OSError, ValueError, RecursionError) as exc:
        raise DialoguePermissionError(stage) from exc
    if owner is None:
        if "owner_revision" in request or "owner_snapshot" in request:
            raise DialoguePermissionError(stage)
    elif revision != owner["revision"] or request.get("owner_snapshot", owner) != owner:
        raise DialoguePermissionError(stage)
    return owner


def valid_id(identifier):
    if not isinstance(identifier, str) or not ID.fullmatch(identifier):
        raise ValueError("invalid dialogue ID")
    return identifier


def workspace(instance):
    root = Path(instance).resolve().parent
    folder = root / "projects/llm_chat"
    check_run({"instance_root": str(root), "workspace": str(folder)})
    if folder.resolve() != folder:
        raise ValueError("dialogue workspace must not redirect")
    return folder


def record_path(folder, identifier, kind):
    valid_id(identifier)
    if kind not in ("request", "answer"):
        raise ValueError("invalid record kind")
    path = folder / (kind + "-" + identifier + ".json")
    if path.resolve() != path or path.is_symlink():
        raise ValueError("record must not redirect")
    return path


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("ambiguous record fields")
    return result


def load_record(folder, identifier, kind):
    path = record_path(folder, identifier, kind)
    if path.stat().st_nlink != 1 or not path.is_file():
        raise ValueError("invalid record file")
    with path.open("rb") as stream:
        raw = stream.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("record too large")
    data = json.loads(raw, object_pairs_hook=unique_fields)
    if not isinstance(data, dict):
        raise ValueError("invalid record")
    # Escaped lone surrogates cannot be sent in a UTF-8 response.
    json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if kind == "request":
        if not isinstance(data.get("model"), str) or not data["model"].strip():
            raise ValueError("invalid recorded model")
        validate_prompt(data.get("prompt"))
    return data


def write_record(folder, identifier, kind, data):
    path = record_path(folder, identifier, kind)
    if path.exists():
        raise ValueError("record already exists")
    pending = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as stream:
            pending = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2)
        os.replace(pending, path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def validate_prompt(prompt):
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT:
        raise ValueError("prompt must be 1–2000 characters")
    return prompt


def named_choices(installed):
    """Only accept a pair rendered from the original, filtered local menu."""
    rows = legacy_models(installed)
    counts = Counter(item["name"] for item in rows)
    choices = {}
    for item in rows:
        name, pin = item["name"], catalog_digest(item.get("digest"))
        if name and name != "auto" and counts[name] == 1 and pin:
            choices[json.dumps([name, pin], separators=(",", ":"))] = (name, pin)
    return choices


def _answer_digest(identifier, request, answer):
    # Local consistency check for a mixed-up or damaged pair of records.
    # This is not an authentication mechanism or a model weight digest.
    body = {k: v for k, v in answer.items() if k != "answer_sha256"}
    raw = json.dumps([identifier, request, body], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def _execution_pin(route, model):
    if "execution" not in route:
        return None
    item = route["execution"]
    if (not isinstance(item, dict) or set(item) != {"model", "digest"} or item["model"] != model
            or not item["digest"] or catalog_digest(item["digest"]) != item["digest"]):
        raise UnconfirmedVersion("invalid routed model version")
    return item["digest"]


def _read_answer(folder, identifier, request):
    answer = load_record(folder, identifier, "answer")
    selected = answer.get("model")
    routed = request["model"] == "auto"
    route = answer.get("routing", {})
    settings = answer.get("settings", {})
    if (not isinstance(answer.get("response"), str) or not answer["response"].strip()
            or not isinstance(settings, dict) or not isinstance(route, dict)
            or ("model" in answer and (not isinstance(selected, str) or not selected.strip()))
            or (not routed and selected and selected != request["model"])
            or answer.get("prompt", request["prompt"]) != request["prompt"]
            or settings.get("prompt", request["prompt"]) != request["prompt"]
            or settings.get("model", selected) != selected):
        raise ValueError("dialogue records disagree")
    # Earlier versions copied the requested executor into model. It was
    # never evidence of the name returned by the engine.
    if "catalog_digest" in request or "catalog_digest" in answer:
        pin = request.get("catalog_digest")
        if (routed or not pin or catalog_digest(pin) != pin or answer.get("catalog_digest") != pin
                or "answer_sha256" not in answer):
            raise ValueError("dialogue version mismatch")
    if "execution" in route:
        if not routed or "answer_sha256" not in answer:
            raise ValueError("unexpected routing version")
        _execution_pin(route, selected)
    if "answer_sha256" in answer or "reported_model" in answer:
        if (answer.get("answer_sha256") != _answer_digest(identifier, request, answer)
                or not selected or selected == "auto" or answer.get("reported_model") != selected
                or answer.get("prompt") != request["prompt"] or settings.get("model") != selected
                or (routed and (not isinstance(route.get("candidates"), list)
                                or selected not in route["candidates"]))):
            raise ValueError("unconfirmed dialogue result")
    return answer


def run_request(identifier, marker=None):
    folder = Path.cwd().resolve()
    data = load_record(folder, identifier, "request")
    if record_path(folder, identifier, "answer").exists():
        raise ValueError("dialogue already has a result")
    prompt = data["prompt"]
    model = data["model"]
    pin = data.get("catalog_digest")
    if "catalog_digest" in data or marker is not None:
        if (model == "auto" or not pin or catalog_digest(pin) != pin or marker != "--catalog=" + pin):
            raise UnconfirmedVersion("manual choice does not match the queued version")
    stage = DialoguePermissionError.BEFORE_SEND
    policy = _queued_policy(folder, data, stage)

    def check_permission():
        _queued_policy(folder, data, stage)

    def before_router():
        nonlocal stage
        check_permission()
        stage = DialoguePermissionError.AFTER_ROUTING

    route = None
    if model == "auto":
        options = {key: data[key] for key in ("hub_model", "hub_pool") if key in data}
        if policy:
            options["owner"] = policy
        model, route = choose_text_model(prompt, before_send=before_router, **options)
        pin = _execution_pin(route, model)
    check_permission()
    if policy and model not in policy["executors"]:
        raise ValueError("executor not authorized by owner")
    result = generate_text(model, prompt, catalog_pin=pin, before_send=check_permission)
    stage = DialoguePermissionError.AFTER_GENERATION
    if route is not None:
        # Older readers reserve the top-level field for a manual request.
        # Store the checked version in the hashed route, not in the request.
        if result.pop("catalog_digest", None) != pin:
            raise UnconfirmedVersion("executor did not confirm routed version")
        result["routing"] = route
    if policy:
        result["owner_revision"] = policy["revision"]
    result["created_at"] = datetime.now(timezone.utc).isoformat()
    result["answer_sha256"] = _answer_digest(identifier, data, result)
    check_permission()
    write_record(folder, identifier, "answer", result)


def _render_answer(answer, data):
    def esc(value):
        return escape(str(value), quote=True)

    if "reported_model" in answer:
        record = '<p>引擎回报型号 ' + esc(answer["reported_model"]) + '（与当时请求一致）</p>'
        if "catalog_digest" in answer:
            record += '<p>发送前与回答后目录版本一致 · ' + esc(answer["catalog_digest"][:12]) + '</p>'
        elif "execution" in answer.get("routing", {}):
            pin = answer["routing"]["execution"]["digest"]
            record += '<p>智能选择的执行模型 · ' + esc(pin[:12]) + ' · 发送前与回答后目录版本一致</p>'
        elif data["model"] == "auto":
            record += '<p>本条记录无法核实智能选择的执行版本。</p>'
    else:
        record = '<p>历史记录缺少引擎回报，型号未核实。</p>'
        if answer.get("model"):
            record += '<p>当时记录的型号 ' + esc(answer["model"]) + '</p>'
    if answer.get("done_reason") == "length":
        record += '<p>这条历史回答达到长度限制，内容可能不完整。</p>'
    if "routing" in answer:
        route = answer["routing"]
        if route.get("router"):
            sources = {"fixed": "固定", "pool": "枢纽池", "owner": "所有者授权", "temporary_default": "临时默认"}
            source = sources.get(str(route.get("hub_source")))
            label = f'（{source}）' if source else ""
            record += '<p>路由枢纽 ' + esc(route["router"]) + label + '</p>'
        record += '<p>路由方式 ' + esc(route.get("method")) + ' · ' + esc(route.get("reason")) + '</p>'
    record += '<h3>模型回答</h3><pre>' + esc(answer["response"]) + '</pre>'
    if "tokens_per_second" in answer:
        record += '<p>生成速度 ' + esc(answer["tokens_per_second"]) + ' tokens/s</p>'
    return record


def history_links(path, jobs):
    if not jobs:
        return ""
    links = [f'<a href="{path}?history">只读查看记录</a>']
    if len(jobs) > RECEIPT_LIMIT:
        oldest = valid_id(jobs[-RECEIPT_LIMIT]["id"])
        links.append(f'<a href="{path}?older={oldest}">更早记录</a>')
    return '<nav>' + ' · '.join(links) + '</nav>'


def render_chat(instance, status, token, jobs, identifier=None, *, issue=None, hold_notice=""):
    def esc(value):
        return escape(str(value), quote=True)

    folder = workspace(instance)
    chat_jobs = [j for j in jobs if j["project"] == "llm_chat"]
    history = "".join('<li><a href="/chat/' + esc(j["id"]) + '">' +
                      esc(j["created_at"]) + " · " + esc(j["state"]) + "</a></li>"
                      for j in reversed(chat_jobs[-RECEIPT_LIMIT:]))
    unavailable = False
    try:
        policy = read_policy(Path(instance).resolve().parent)
    except (OSError, ValueError, RecursionError):
        # Keep receipts available without offering an unauthorised form.
        policy, unavailable = None, True
    choices = {} if unavailable else named_choices(status["installed"])
    opts = "".join('<option value="' + esc(value) + '">' + esc(name) + ' · ' + pin[:12] + '</option>'
                   for value, (name, pin) in choices.items() if not policy or name in policy["executors"])
    if not unavailable and (status.get("auto_available") or opts) and (not policy or (policy["hubs"] and policy["executors"])):
        opts = '<option value="auto">智能选择模型（推荐）</option>' + opts
    form = '<p>未发现本地 Ollama 引擎。</p>'
    if policy and not opts and (status["api"] == "ready" or status.get("auto_available") or choices):
        form = '<p>当前授权和模型目录下没有可选的对话模型，请核对执行模型许可和安装记录。</p>'
    job = None
    record_issue = ""
    if identifier is not None:
        valid_id(identifier)
        job = next((j for j in chat_jobs if j["id"] == identifier), None)
        if job is None:
            raise ValueError("unknown dialogue")
        # Verify the pair before showing either half. A valid JSON request
        # alone might have been copied from a different completed dialogue.
        try:
            data = load_record(folder, identifier, "request")
        except FileNotFoundError:
            record_issue = "找不到这次对话的问题记录。"
        except (OSError, ValueError, RuntimeError):
            record_issue = "问题记录损坏或无法安全读取。"
        else:
            if job["state"] == "succeeded":
                try:
                    if job.get("exit_code", 0) != 0:
                        raise ValueError("conflicting dialogue exit status")
                    answer = _read_answer(folder, identifier, data)
                except FileNotFoundError:
                    record_issue = "任务已结束，但找不到这次对话的回答。"
                except (OSError, ValueError, RuntimeError):
                    record_issue = "回答记录损坏、无法安全读取或与本次请求不符。"
    if not hold_notice and opts and not record_issue and (not job or job["state"] not in ("pending", "running")):
        revision = policy["revision"] if policy else ""
        field = ('<input type="hidden" name="submission" value="' + valid_id(issue("chat_run", owner_revision=revision)) + '">'
                 if issue else "")
        form = ('<form method="post" action="/actions"><input type="hidden" name="token" value="' + esc(token) + '">'
                + field + '<label>本地模型 <select name="model">' + opts + '</select></label>'
                '<label>问题（最多 2000 字符）<textarea name="prompt" maxlength="2000" rows="7" required></textarea></label>'
                '<button name="action" value="chat_run">发送到后台队列</button></form>')
    if hold_notice:
        form = ""
    if unavailable:
        form = '<p>当前无法核实对话授权，已暂停发送。可查看原任务。</p>'
    elif status.get("studio_only") or len(choices) < len(status["installed"]):
        form = (form if opts else "") + '<p>此页无法核实部分模型的安装来源或唯一版本，已排除这些手选项。请在原工作台核对安装记录。</p>'
    record = ""
    refresh = ""
    if record_issue:
        record = ('<section><h2>本次对话 · ' + esc(job["state"]) + '</h2><p>任务编号 <code>' + identifier +
                  '</code></p><p>' + record_issue + '未展示未经核实的内容，未重新发送。</p>'
                  '<a href="/chat?history">查看对话记录</a></section>')
        form = '<p>此页仅供核对。刷新只会重新读取记录。</p>'
    elif job is not None:
        record = '<section><h2>本次对话 · ' + esc(job["state"]) + '</h2><p>' + esc(data["model"]) + '</p><h3>你的问题</h3><pre>' + esc(data["prompt"]) + '</pre>'
        if catalog_digest(data.get("catalog_digest")):
            record += '<p>手选登记版本 · ' + esc(catalog_digest(data["catalog_digest"])[:12]) + '</p>'
        if job["state"] == "succeeded":
            record += _render_answer(answer, data)
        elif job["state"] == "pending":
            record += ('<p>已登记，暂缓执行。请保留原任务。</p>' if hold_notice else
                       '<p>等待队列执行。若有旧任务阻塞，请<a href="/">返回控制台执行下一项</a>。</p>')
            refresh = '<meta http-equiv="refresh" content="3">'
        elif job["state"] == "running":
            refresh = '<meta http-equiv="refresh" content="3">'
        else:
            notice = DialoguePermissionError.notices.get(job.get("exit_code")) if job["state"] == "failed" else None
            notice = notice or result_notice(job) or "任务未成功，请检查日志。"
            record += '<p>' + esc(notice) + '不会自动重试。</p>'
        record += '</section>'
        if not hold_notice and job["state"] in ("pending", "running"):
            form = '<p>计算在后台继续。<a href="/chat">提交其他问题</a>，或留在此页查看结果。</p>'
    if hold_notice:
        form += '<p role="status">' + esc(hold_notice) + ' 已暂停发送，原记录仍可查看。处理后请刷新。</p>'
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">' +
            refresh + '<title>本地 AI 对话</title><style>body{background:#10141c;color:#e6eaf1;font:16px/1.7 system-ui,sans-serif;max-width:900px;margin:32px auto;padding:0 20px}a{color:#bbdcff}label,button,textarea{display:block;margin:12px 0}textarea{width:100%;box-sizing:border-box;resize:vertical}select,button,textarea{padding:9px;color:#e6eaf1;background:#25374d;border:1px solid #52657d;border-radius:6px;font:inherit}section{background:#191f2b;padding:20px;border-radius:9px;margin:16px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit}</style></head><body>'
            '<nav><a href="/">控制台</a> · <a href="/chat">新问题</a> · <a href="/model-lab">模型实验室</a></nav><h1>本地 AI 对话</h1>' +
            record + '<section><p>本机运行引擎 Ollama · ' + esc(status["api"]) + '</p>' + form +
            '<p>单轮问答；默认由本地模型判断执行模型，也可手动指定。引擎按需启动。8192 上下文、最多1024输出 token，完成后请求释放模型。记录保留在私人实例，不自动写入长期记忆。若队列繁忙，等待 FIFO 执行。</p></section>'
            '<section><h2>最近对话</h2><ul>' + (history or '<li>暂无</li>') + '</ul>' +
            history_links("/chat", chat_jobs) + '</section></body></html>')


if __name__ == "__main__":
    try:
        if len(sys.argv) not in (2, 3):
            raise ValueError("expected dialogue ID")
        run_request(*sys.argv[1:])
    except (UnconfirmedModel, IncompleteText, UnconfirmedVersion, DialoguePermissionError) as exc:
        print("Dialogue failed: " + type(exc).__name__, file=sys.stderr)
        raise SystemExit(exc.exit_code)
    except (OSError, HTTPException, ValueError, KeyError, TypeError) as exc:
        print("Dialogue failed: " + type(exc).__name__, file=sys.stderr)
        raise SystemExit(1)
