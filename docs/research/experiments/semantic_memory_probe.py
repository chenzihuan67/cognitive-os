"""Actual pinned local CPU embedding, synthetic source-bound memory holdout.

Run only from requirements-semantic-lab venv, with exact public model files.
No provider or actual user information. Returns candidate ranks, not truth.
"""
import argparse
import json
from pathlib import Path
import tempfile
import time
import subprocess
import sys

from cognitive_os import file_cli,file_memory as fm,file_semantic as sem,file_workflow as wf
from cognitive_os.vault_candidate import hashfile

# IDs and text are invented before measuring. No optimization on these questions.
QUOTES=[
    ("aquarium","ORCHID aquarium water must stay at 24 degrees Celsius."),
    ("train","MAPLE train leaves at 07:40 for Osaka."),
    ("budget","CEDAR purchase budget is forty thousand yen."),
    ("meeting","LILAC の会議は水曜日の午後三時に始まる。"),
    ("battery","BIRCH 电池充电到百分之八十后停止。"),
    ("greenhouse","JUNIPER 雨天关闭温室屋顶通风窗。"),
    ("coffee","WILLOW coffee beans are stored in an airtight jar."),
    ("hidden","ASH 这份合同的草案尚未获得批准。"),
]
# Expected related candidate, not a generated factual answer.
POSITIVES=[
    ("鱼缸水温应该是多少","aquarium"),("水槽の温度設定は何度","aquarium"),
    ("去大阪的列车几点发车","train"),("When does the Osaka service depart?","train"),
    ("采购可以花多少钱","budget"),("購入の予算はいくらですか","budget"),
    ("When is the Wednesday appointment?","meeting"),("周三几点开会","meeting"),
    ("At what percentage should the battery stop charging?","battery"),("充電を何パーセントでやめる","battery"),
    ("What to do with the roof vents when it rains?","greenhouse"),("雨の日の温室の換気口","greenhouse"),
    ("咖啡豆应该存放在哪里","coffee"),("珈琲の豆を保存する容器","coffee"),
]
# These deliberately expose that nearest-neighbor always ranks something.
NON_MATCHES=["The aquarium temperature must be 40 degrees Celsius.",
             "The Osaka train departs at 11:30.","The meeting was cancelled.",
             "The contract draft is now approved.","What is the capital of Argentina?",
             "How many moons orbit Mars?"]

# Harder independent corpus: closely related entries with different numbers,
# directions, dates and entities. No threshold derived from the first run.
HARD_QUOTES=[
    ("local","ALPHA Osaka local train departs at 07:40."),
    ("express","BETA Osaka express train departs at 11:30."),
    ("kyoto","GAMMA Kyoto express train departs at 07:40."),
    ("wed_finance","DELTA Wednesday finance review begins at 15:00."),
    ("thu_finance","EPSILON Thursday finance review begins at 15:00."),
    ("wed_retro","ZETA Wednesday project retrospective begins at 15:00."),
    ("charge","ETA Battery charging stops at 80 percent."),
    ("discharge","THETA Battery discharging stops at 20 percent."),
]
HARD_POSITIVES=[
    ("大阪的普通列车何时发车","local"),("大阪行きの急行は何時","express"),
    ("京都へ向かう急行の出発時間","kyoto"),
    ("周三财务审查几点开始","wed_finance"),("木曜日の財務レビューの時刻","thu_finance"),
    ("Wednesday project retrospective schedule","wed_retro"),
    ("电池的充电上限是多少","charge"),("放電を止める残量は何パーセント","discharge"),
    ("Which express leaves at eleven thirty?","express"),
    ("哪班去京都的列车是早上七点四十出发","kyoto"),
    ("Wednesday finance review, not the retrospective","wed_finance"),
    ("Stop battery charging when eighty percent full","charge"),
]
HARD_NEGATIVES=["Osaka express train leaves at 07:40.","Thursday project retrospective begins at 15:00.",
                "Battery charging stops at 20 percent.","Tell me the price of a coffee."]


def fixture(base,quotes=QUOTES,hidden=True):
    root=base/"butler-files-lab-semantic"
    file_cli.create(root)
    (root/"inbox"/"notes.txt").write_text("\n".join(text for _,text in quotes)+"\n",encoding="utf8")
    selected=file_cli.ingest(root,"synthetic")["files"]
    plan=wf.create_plan(root,[selected[0]["occurrence"]],[text.split()[0] for _,text in quotes])
    p=(root,plan["plan_id"],plan["plan_sha256"])
    pending=wf.advance(*p)
    wf.decide(*p,pending["review_binding"],"reviewed")
    fm.initialize(root)
    for index,(entry,_) in enumerate(quotes):
        args=(root,entry,0,p[1],p[2],index,0,"fact","unknown")
        offer=fm.preview(*args)
        fm.remember(*args,offer["binding"])
    return root,[entry+":1" for entry,_ in (quotes[:-1] if hidden else quotes)]


def peak_kib():
    if sys.platform.startswith("linux"):
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,"linux_process_peak_rss"
    if sys.platform=="win32":
        import ctypes as c
        from ctypes import wintypes as w
        class Counters(c.Structure):
            _fields_=[("cb",w.DWORD),("PageFaultCount",w.DWORD)]+[
                (name,c.c_size_t) for name in ("PeakWorkingSetSize","WorkingSetSize",
                "QuotaPeakPagedPoolUsage","QuotaPagedPoolUsage","QuotaPeakNonPagedPoolUsage",
                "QuotaNonPagedPoolUsage","PagefileUsage","PeakPagefileUsage")]
        k=c.WinDLL("kernel32",use_last_error=True)
        k.GetCurrentProcess.argtypes=[]
        k.GetCurrentProcess.restype=w.HANDLE
        api=c.WinDLL("psapi",use_last_error=True)
        api.GetProcessMemoryInfo.argtypes=[w.HANDLE,c.POINTER(Counters),w.DWORD]
        api.GetProcessMemoryInfo.restype=w.BOOL
        counters=Counters()
        counters.cb=c.sizeof(counters)
        if not api.GetProcessMemoryInfo(k.GetCurrentProcess(),c.byref(counters),counters.cb):
            raise c.WinError(c.get_last_error())
        return counters.PeakWorkingSetSize//1024,"windows_process_peak_working_set"
    return None,"unmeasured"


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public_model",type=Path)
    parser.add_argument("--hard",action="store_true")
    parser.add_argument("--output",type=Path)
    parser.add_argument("--check-probe",action="store_true")
    args=parser.parse_args()
    wf.block_parent_network()
    start=time.monotonic()
    embedder=sem.PublicEmbedding(args.public_model)
    load_ms=round((time.monotonic()-start)*1000,2)
    cases=[]
    positives_set,negative_set=(HARD_POSITIVES,HARD_NEGATIVES) if args.hard else (POSITIVES,NON_MATCHES)
    with tempfile.TemporaryDirectory(prefix="semantic-probe-") as tmp:
        root,selection=fixture(Path(tmp),HARD_QUOTES if args.hard else QUOTES,hidden=not args.hard)
        before=hashfile(root/fm.DB_NAME)
        vault=hashfile(root/"vault"/"vault.db")
        for query,expected in positives_set+[(q,None) for q in negative_set]:
            lexical=fm.recall(root,selection,query,backend="direct")
            start=time.monotonic()
            semantic=sem.rank(root,selection,query,embedder)
            candidates=semantic["candidates"]
            assert all(c["entry"]!="hidden" for c in candidates)
            assert not semantic["exact_match_claimed"] and not semantic["claim_truth_verified"]
            cases.append({"query":query,"expected_related_entry":expected,
                          "literal_hits":[h["entry"] for h in lexical["hits"]],
                          "ranked":[{"entry":h["entry"],"cosine":h["cosine"]} for h in candidates],
                          "rank_ms":round((time.monotonic()-start)*1000,2)})
        command=[sys.executable,"-m","cognitive_os.file_semantic",str(root),
                 "--public-model-dir",str(args.public_model.absolute()),
                 "--query",positives_set[0][0]]
        for selected in selection:
            command.extend(["--select",selected])
        cli=subprocess.run(command,capture_output=True,timeout=90)
        assert cli.returncode==0,cli.stderr.decode(errors="replace")
        cli_result=json.loads(cli.stdout)
        assert cli_result["model_revision"]==sem.REVISION
        assert [h["entry"] for h in cli_result["candidates"]]==[h["entry"] for h in cases[0]["ranked"]]
        assert before==hashfile(root/fm.DB_NAME) and vault==hashfile(root/"vault"/"vault.db")
        file_cli.withdraw(root,"synthetic")
        try:
            sem.rank(root,selection,"coffee",embedder)
        except ValueError:
            revoked=True
        else:
            raise AssertionError("withdrawn memory still ranked")
    positives=[c for c in cases if c["expected_related_entry"] is not None]
    peak,peak_kind=peak_kib()
    report={"suite":"source-bound-semantic-probe:1","synthetic":True,
                      "model_revision":sem.REVISION,"corpus":"closely_related" if args.hard else "distinct_topics",
                      "load_ms":load_ms,"cli_differential":True,
                      "peak_rss_kib":peak,"peak_kind":peak_kind,
                      "cpu_threads":2,"gpu":False,"positive_cases":len(positives),
                      "literal_related_hits":sum(c["expected_related_entry"] in c["literal_hits"] for c in positives),
                      "semantic_top1":sum(c["ranked"][0]["entry"]==c["expected_related_entry"] for c in positives),
                      "semantic_top3":sum(any(r["entry"]==c["expected_related_entry"] for r in c["ranked"]) for c in positives),
                      "negative_cases":len(negative_set),"negatives_ranked":sum(bool(c["ranked"]) for c in cases if c["expected_related_entry"] is None),
                      "withdrawal_denied":revoked,"db_readonly":True,"truth_qualified":False,
                      "production_approved":False,"cases":cases}
    if args.output:
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(json.dumps(report,ensure_ascii=False,indent=2))
    if args.check_probe:
        # Smoke bounds, not a release truth or accuracy qualification.
        assert report["semantic_top3"] >= (8 if args.hard else 12)
        assert report["negatives_ranked"]==report["negative_cases"] and report["withdrawal_denied"]
        assert report["db_readonly"] and report["cli_differential"] and not report["truth_qualified"]


if __name__=="__main__":
    main()
