"""Private model test page; no arbitrary files or commands accepted."""
from contextlib import closing
from html import escape
import json
from pathlib import Path
import re

from .policy import check_run
from .chat_page import RECEIPT_LIMIT, history_links, named_choices, unique_fields, valid_id
from .ollama_adapter import LIMIT, catalog_digest, report_digest, result_notice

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
        try:
            if NAME.fullmatch(path.name) and not path.is_symlink() and path.resolve() == path and path.is_file():
                info = path.stat()
                if info.st_nlink == 1:
                    candidates.append((info.st_mtime, path.name))
        except (OSError, RuntimeError):
            # A missing or redirected file must not hide unrelated records.
            continue
    return [name for _, name in sorted(candidates, reverse=True)[:30]]


def _check_report(identifier, report, queue, require_job):
    if not isinstance(report, dict):
        raise ValueError("invalid report")
    row = None
    if queue is not None:
        with closing(queue.connect()) as db:
            row = db.execute("SELECT state, exit_code, argv FROM jobs WHERE id=? AND project='llm_sample'",
                             (identifier,)).fetchone()
    # Historical random filenames have no job association. Never infer one
    # by timestamp, by filename prefix or by the current installed catalogue.
    if not require_job and row is None and report.keys().isdisjoint({"lab_job", "catalog_digest", "report_sha256"}):
        return
    pin, model, kind = (report.get(k) for k in ("catalog_digest", "model", "kind"))
    if (report.get("lab_job") != identifier or not pin or catalog_digest(pin) != pin
            or not isinstance(model, str) or not model or model == "auto" or kind not in ("text", "embedding")
            or (report.get("reported_model") != model and
                not (kind == "embedding" and "reported_model" in report and report["reported_model"] is None))
            or report.get("report_sha256") != report_digest(report)):
        raise ValueError("report does not match selected test")
    if kind == "text":
        settings = report.get("settings")
        if (not isinstance(report.get("response"), str) or not report["response"].strip()
                or report.get("done_reason") not in (None, "stop")
                or not isinstance(report.get("prompt"), str) or not report["prompt"].strip()
                or not isinstance(settings, dict) or settings.get("model") != model
                or settings.get("prompt") != report["prompt"]):
            raise ValueError("incomplete text report")
    else:
        inputs = report.get("inputs")
        scores = (report.get("related_similarity"), report.get("unrelated_similarity"))
        if (type(report.get("dimensions")) is not int or report["dimensions"] <= 0
                or not isinstance(inputs, list) or len(inputs) != 3
                or not all(isinstance(item, str) and item.strip() for item in inputs)
                or not all(type(x) in (int, float) and abs(x) <= 1 + 1e-12 for x in scores)):
            raise ValueError("incomplete embedding report")
    if queue is not None:
        if row is None or row["state"] != "succeeded" or row["exit_code"] != 0 or not isinstance(row["argv"], str):
            raise ValueError("test not confirmed complete")
        argv = json.loads(row["argv"])
        if (not isinstance(argv, list) or len(argv) != 6
                or argv[2:] != [model, kind, "--catalog=" + pin, "--job=" + identifier]):
            raise ValueError("report does not match queued test")


def read_result(instance, name, queue=None, *, require_job=False):
    if not NAME.fullmatch(name):
        raise ValueError("invalid result name")
    path = result_folder(instance) / name
    if path.resolve() != path or path.stat().st_nlink != 1 or not path.is_file():
        raise ValueError("invalid result path")
    with path.open("rb") as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("result exceeds limit")
    text = data.decode("utf-8")
    _check_report(name[7:-5], json.loads(text, object_pairs_hook=unique_fields), queue, require_job)
    return text


def render_lab(instance, status, token, jobs, *, issue=None, selected=None, queue=None, hold_notice=""):
    esc = lambda value: escape(str(value), quote=True)
    choices = named_choices(status["installed"])
    opts = "".join('<option value="' + esc(value) + '">' + esc(name) + ' · ' + pin[:12] + '</option>'
                   for value, (name, pin) in choices.items())
    rows = []
    report_issue = ""
    history = [j for j in jobs if j["project"] == "llm_sample"]
    recent = history[-RECEIPT_LIMIT:][::-1]
    if selected is not None:
        valid_id(selected)
        chosen = next((j for j in history if j["id"] == selected), None)
        if not chosen:
            raise ValueError("unknown test")
        recent = [chosen] + [j for j in recent if j["id"] != selected]
        if chosen["state"] == "succeeded":
            # Only verify the selected job. The download checks it again,
            # since its bytes or the task might change after this page loads.
            try:
                if chosen.get("exit_code") != 0:
                    raise ValueError("conflicting exit status")
                read_result(instance, "sample-" + selected + ".json", queue, require_job=True)
            except FileNotFoundError:
                report_issue = ("任务已结束，但找不到对应报告。未重新执行。"
                                "旧版报告可能未登记任务编号，可在私人测试结果中单独查阅。")
            except (OSError, ValueError, RuntimeError):
                report_issue = "无法核对这份报告。文件可能损坏、无法读取或与原任务不符。未重新执行。"
    files = result_files(instance)
    links = "".join('<li><a href="/model-results/' + name + '">' + name + '</a></li>'
                    for name in files if not report_issue or name != "sample-" + selected + ".json")
    for job in recent:
        name = "sample-" + job["id"] + ".json"
        focused = job["id"] == selected
        link = ""
        if focused and report_issue:
            link = ' · ' + report_issue
        elif job["state"] == "succeeded" and job.get("exit_code") == 0:
            if focused or name in files:
                link = ' · <a href="/model-results/' + name + '">核对本次报告</a>'
            else:
                link = ' · <a href="/model-lab?job=' + valid_id(job["id"]) + '#selected">查找对应报告</a>'
        start = '<li id="selected"><strong>本次任务</strong> · ' if focused else "<li>"
        label = job["id"] if focused else job["id"][:12]
        rows.append(start + esc(label) + " · " + esc(job["state"]) +
                    " · " + esc(job["created_at"]) + " " + esc(result_notice(job)) + link + "</li>")
    form = ""
    if report_issue:
        form = '<p>此页仅供核对。刷新不会重跑实验。<a href="/model-lab?history">查看实验记录</a> · <a href="/model-lab">返回模型实验室</a></p>'
    elif opts and not hold_notice:
        form = '<form method="post" action="/actions"><input type="hidden" name="token" value="' + esc(token) + '">'
        if issue:
            form += '<input type="hidden" name="submission" value="' + valid_id(issue("model_run")) + '">'
        form += '<label>本地模型与版本 <select style="max-width:100%" name="model">' + opts + '</select></label>'
        form += '<label>测试类型 <select name="kind"><option value="text">中文生成</option><option value="embedding">语义相似度</option></select></label>'
        form += '<button name="action" value="model_run">提交后台测试</button></form>'
    if hold_notice:
        form += '<p role="status">' + esc(hold_notice) + ' 已暂停提交实验，原记录仍可查看。处理后请刷新。</p>'
    if len(choices) < len(status["installed"]):
        form += '<p>部分模型无法唯一确认本机版本，已从选项中排除。请核对模型目录。</p>'
    if status.get("studio_only"):
        form += '<p>此页无法核实部分模型的安装来源，已排除这些选项。请在原工作台核对安装记录。</p>'
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>模型实验室</title><style>body{background:#10141c;color:#e6eaf1;font:16px/1.7 system-ui,sans-serif;max-width:900px;margin:32px auto;padding:0 20px}a{color:#bbdcff}label,button{display:block;margin:12px 0}select,button{padding:9px;color:#e6eaf1;background:#25374d;border:1px solid #52657d;border-radius:6px}section{background:#191f2b;padding:20px;border-radius:9px;margin:16px 0}li{overflow-wrap:anywhere}</style></head><body>'
            '<a href="/">返回控制台</a><h1>模型实验室</h1><section><p>Ollama API：' + esc(status["api"]) + '</p>' + form +
            '<p>每次仅测试一个模型，按需启动 Ollama 后验证实际能力。后台按提交顺序执行新批准的实验。旧任务阻塞时请返回控制台查看。刷新此页面查看结果。测试会请求释放模型，实际显存回收需另行核实。</p></section>'
            '<section><h2>最近语言模型任务</h2><ul>' + ("".join(rows) or '<li>暂无</li>') + '</ul>' +
            history_links("/model-lab", history) + '</section>'
            '<section><h2>私人测试结果</h2><p>结果中的 model 是请求的型号。reported_model 是引擎回报的型号，'
            '缺失或为空时无法核实。catalog_digest 记录提交和执行时核对的目录版本，不能证明实际载入的权重。'
            '未标任务号的旧报告只供查阅。</p><ul>' +
            (links or '<li>暂无</li>') + '</ul></section></body></html>')
