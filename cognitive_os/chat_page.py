"""Private single-turn dialogue workspace and browser UI."""
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path
import re
import sys
from http.client import HTTPException
from tempfile import NamedTemporaryFile
import os

if __package__:
    from .ollama_adapter import generate_text
    from .model_router import choose_text_model
    from .owner_control import current_policy, read_policy
    from .policy import check_run
else:
    from ollama_adapter import generate_text
    from model_router import choose_text_model
    from owner_control import current_policy, read_policy
    from policy import check_run

ID = re.compile(r"[0-9a-f]{32}\Z")
MAX_PROMPT = 2000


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


def load_record(folder, identifier, kind):
    path = record_path(folder, identifier, kind)
    with path.open("rb") as stream:
        raw = stream.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("record too large")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("invalid record")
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


def run_request(identifier):
    folder = Path.cwd().resolve()
    data = load_record(folder, identifier, "request")
    prompt = validate_prompt(data["prompt"])
    model = data["model"]
    policy = current_policy(folder, data.get("owner_revision"))
    route = None
    if model == "auto":
        options = {key: data[key] for key in ("hub_model", "hub_pool") if key in data}
        if policy:
            options["owner"] = policy
        model, route = choose_text_model(prompt, **options)
    latest = current_policy(folder, policy["revision"] if policy else None)
    if latest != policy:
        raise ValueError("owner policy changed during routing")
    if policy and model not in policy["executors"]:
        raise ValueError("executor not authorized by owner")
    result = generate_text(model, prompt)
    if route is not None:
        result["routing"] = route
    if policy:
        result["owner_revision"] = policy["revision"]
    result["created_at"] = datetime.now(timezone.utc).isoformat()
    write_record(folder, identifier, "answer", result)


def render_chat(instance, status, token, jobs, identifier=None):
    def esc(value):
        return escape(str(value), quote=True)

    folder = workspace(instance)
    chat_jobs = [j for j in jobs if j["project"] == "llm_chat"]
    history = "".join('<li><a href="/chat/' + esc(j["id"]) + '">' +
                      esc(j["created_at"]) + " · " + esc(j["state"]) + "</a></li>"
                      for j in reversed(chat_jobs[-30:]))
    policy = read_policy(Path(instance).resolve().parent)
    opts = "".join('<option value="' + esc(m["name"]) + '">' + esc(m["name"]) + '</option>'
                   for m in status["installed"] if not policy or m["name"] in policy["executors"])
    if (status.get("auto_available") or opts) and (not policy or (policy["hubs"] and policy["executors"])):
        opts = '<option value="auto">智能选择模型（推荐）</option>' + opts
    form = '<p>未发现本地 Ollama 引擎。</p>'
    if opts:
        form = ('<form method="post" action="/actions"><input type="hidden" name="token" value="' + esc(token) + '">'
                '<label>本地模型 <select name="model">' + opts + '</select></label>'
                '<label>问题（最多 2000 字符）<textarea name="prompt" maxlength="2000" rows="7" required></textarea></label>'
                '<button name="action" value="chat_run">发送到后台队列</button></form>')
    record = ""
    refresh = ""
    if identifier is not None:
        valid_id(identifier)
        job = next((j for j in chat_jobs if j["id"] == identifier), None)
        if job is None:
            raise ValueError("unknown dialogue")
        data = load_record(folder, identifier, "request")
        record = '<section><h2>本次对话 · ' + esc(job["state"]) + '</h2><p>' + esc(data["model"]) + '</p><h3>你的问题</h3><pre>' + esc(data["prompt"]) + '</pre>'
        if job["state"] == "succeeded":
            answer = load_record(folder, identifier, "answer")
            record += '<p>实际执行模型：' + esc(answer.get("model", data["model"])) + '</p>'
            if "routing" in answer:
                route = answer["routing"]
                if route.get("router"):
                    source = {"fixed": "固定", "pool": "枢纽池", "owner": "所有者授权", "temporary_default": "临时默认"}.get(route.get("hub_source"))
                    label = f'（{source}）' if source else ""
                    record += '<p>路由枢纽：' + esc(route["router"] + label) + '</p>'
                record += '<p>路由方式：' + esc(route.get("method")) + ' · ' + esc(route.get("reason")) + '</p>'
            record += '<h3>模型回答</h3><pre>' + esc(answer["response"]) + '</pre>'
            if "tokens_per_second" in answer:
                record += '<p>生成速度：' + esc(answer["tokens_per_second"]) + ' tokens/s</p>'
        elif job["state"] == "pending":
            record += '<p>等待队列执行。若有旧任务阻塞，请<a href="/">返回控制台执行下一项</a>。</p>'
            refresh = '<meta http-equiv="refresh" content="3">'
        elif job["state"] == "running":
            refresh = '<meta http-equiv="refresh" content="3">'
        else:
            record += '<p>任务未成功，请检查日志。不会自动重试。</p>'
        record += '</section>'
        if job["state"] in ("pending", "running"):
            form = '<p>计算在后台继续。<a href="/chat">提交其他问题</a>，或留在此页查看结果。</p>'
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">' +
            refresh + '<title>本地 AI 对话</title><style>body{background:#10141c;color:#e6eaf1;font:16px/1.7 system-ui,sans-serif;max-width:900px;margin:32px auto;padding:0 20px}a{color:#bbdcff}label,button,textarea{display:block;margin:12px 0}textarea{width:100%;box-sizing:border-box;resize:vertical}select,button,textarea{padding:9px;color:#e6eaf1;background:#25374d;border:1px solid #52657d;border-radius:6px;font:inherit}section{background:#191f2b;padding:20px;border-radius:9px;margin:16px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit}</style></head><body>'
            '<nav><a href="/">控制台</a> · <a href="/chat">新问题</a> · <a href="/model-lab">模型实验室</a></nav><h1>本地 AI 对话</h1>' +
            record + '<section><p>Ollama：' + esc(status["api"]) + '</p>' + form +
            '<p>单轮问答；默认由本地模型判断执行模型，也可手动指定。引擎按需启动。8192 上下文、最多1024输出 token，完成后请求释放模型。记录保留在私人实例，不自动写入长期记忆。若队列繁忙，等待 FIFO 执行。</p></section>'
            '<section><h2>最近对话</h2><ul>' + (history or '<li>暂无</li>') + '</ul></section></body></html>')


if __name__ == "__main__":
    try:
        if len(sys.argv) != 2:
            raise ValueError("expected dialogue ID")
        run_request(sys.argv[1])
    except (OSError, HTTPException, ValueError, KeyError, TypeError) as exc:
        print("Dialogue failed: " + type(exc).__name__, file=sys.stderr)
        raise SystemExit(1)
