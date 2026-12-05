"""Private model test page; no arbitrary files or commands accepted."""
from html import escape
from pathlib import Path
import re

from .policy import check_run

NAME = re.compile(r"sample-[0-9a-f]{32}\.json\Z")


def result_folder(instance):
    root = Path(instance).resolve().parent
    folder = root / "projects/llm_sample"
    check_run({"instance_root": str(root), "workspace": str(folder)})
    if folder.resolve() != folder:
        raise ValueError("result folder must not redirect")
    return folder


def result_files(instance):
    folder = result_folder(instance)
    if not folder.is_dir():
        return []
    candidates = []
    for path in folder.glob("sample-*.json"):
        if NAME.fullmatch(path.name) and path.resolve() == path and path.is_file():
            candidates.append((path.stat().st_mtime, path.name))
    return [name for _, name in sorted(candidates, reverse=True)[:30]]


def read_result(instance, name):
    if not NAME.fullmatch(name):
        raise ValueError("invalid result name")
    path = result_folder(instance) / name
    if path.resolve() != path or not path.is_file():
        raise ValueError("invalid result path")
    with path.open("rb") as stream:
        data = stream.read(4 * 1024 * 1024 + 1)
    if len(data) > 4 * 1024 * 1024:
        raise ValueError("result exceeds limit")
    return data.decode("utf-8")


def render_lab(instance, status, token, jobs):
    esc = lambda value: escape(str(value), quote=True)
    opts = "".join('<option value="' + esc(m["name"]) + '">' + esc(m["name"]) + '</option>'
                   for m in status["installed"])
    links = "".join('<li><a href="/model-results/' + name + '">' + name + '</a></li>'
                    for name in result_files(instance))
    rows = "".join("<li>" + esc(j["id"][:12]) + " · " + esc(j["state"]) +
                   " · " + esc(j["created_at"]) + "</li>"
                   for j in reversed(jobs[-30:]) if j["project"] == "llm_sample")
    form = ""
    if opts:
        form = '<form method="post" action="/actions"><input type="hidden" name="token" value="' + esc(token) + '">'
        form += '<label>本地模型 <select name="model">' + opts + '</select></label>'
        form += '<label>测试类型 <select name="kind"><option value="text">中文生成</option><option value="embedding">语义相似度</option></select></label>'
        form += '<button name="action" value="model_run">提交后台测试</button></form>'
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>模型实验室</title><style>body{background:#10141c;color:#e6eaf1;font:16px/1.7 system-ui,sans-serif;max-width:900px;margin:32px auto;padding:0 20px}a{color:#bbdcff}label,button{display:block;margin:12px 0}select,button{padding:9px;color:#e6eaf1;background:#25374d;border:1px solid #52657d;border-radius:6px}section{background:#191f2b;padding:20px;border-radius:9px;margin:16px 0}li{overflow-wrap:anywhere}</style></head><body>'
            '<a href="/">返回控制台</a><h1>模型实验室</h1><section><p>Ollama API：' + esc(status["api"]) + '</p>' + form +
            '<p>每次仅测试一个模型，按需启动 Ollama 后验证实际能力。后台按 FIFO 执行新批准的实验；旧任务阻塞时请返回控制台执行积压任务。刷新此页面查看结果。请求结束后释放模型。此页面不自动刷新。</p></section>'
            '<section><h2>最近语言模型任务</h2><ul>' + (rows or '<li>暂无</li>') + '</ul></section>'
            '<section><h2>私人测试结果</h2><ul>' + (links or '<li>暂无</li>') + '</ul></section></body></html>')
