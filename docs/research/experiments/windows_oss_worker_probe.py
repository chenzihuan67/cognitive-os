"""Real pinned Convira AppContainer launcher + actual Python OCR/parser workers.

Hosted Windows synthetic qualification only. Never run on a real instance or
grant any pre-existing path. The code copies a limited runner Python runtime
into fresh scratch and grants only the copies, with no network capability.
"""
import argparse
import base64
import ctypes
import json
import os
import re
import select
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import time
import uuid

from cognitive_os import file_parsers, file_ocr
from cognitive_os.ocr_worker import REVISION, checked_data
from cognitive_os.worker_transport import run_worker

MAX_COPY = 512 << 20
UPSTREAM = "9013c323725155f1e2e3e95c597715c172dff0c1"
PROBE = r"""
import json,sys
stage="imports"
try:
    import ctypes as c,socket,subprocess
    from pathlib import Path
    from runpy import run_path
    from ctypes import wintypes as w
    stage="arguments"
    allowed,forbidden,port=sys.argv[1:]
    stage="token"
    k=c.WinDLL('kernel32',use_last_error=True)
    a=c.WinDLL('advapi32',use_last_error=True)
    k.GetCurrentProcess.restype=w.HANDLE
    k.CloseHandle.argtypes=[w.HANDLE]
    a.OpenProcessToken.argtypes=[w.HANDLE,w.DWORD,c.POINTER(w.HANDLE)]
    a.GetTokenInformation.argtypes=[w.HANDLE,c.c_int,c.c_void_p,w.DWORD,c.POINTER(w.DWORD)]
    token=w.HANDLE()
    assert a.OpenProcessToken(k.GetCurrentProcess(),8,c.byref(token))
    def query(which):
        size=w.DWORD()
        a.GetTokenInformation(token,which,None,0,c.byref(size))
        assert 0<size.value<=65536
        buf=c.create_string_buffer(size.value)
        assert a.GetTokenInformation(token,which,buf,size,c.byref(size))
        return c.cast(buf,c.POINTER(w.DWORD))[0]
    is_appcontainer=query(29)==1
    capabilities=query(30)
    k.CloseHandle(token)
    stage="nested_job"
    limits=run_path(str(Path(__file__).with_name('worker_limits.py')))['apply_windows_job']()
    stage="acl"
    checks={'appcontainer_token':is_appcontainer,'zero_capabilities':capabilities==0,
    'positive_read':Path(allowed).read_bytes()==b'public synthetic probe',
    'job_membership':limits['job_assigned'],'single_process':limits['active_processes']==1}
    try:
        Path(forbidden).read_bytes()
    except PermissionError: checks['denied_read']=True
    else: checks['denied_read']=False
    try:
        with open(allowed,'r+b'): pass
    except PermissionError: checks['denied_write']=True
    else: checks['denied_write']=False
    stage="loopback"
    network_error=0
    network_outcome="unexpected_connection"
    try:
        with socket.create_connection(('127.0.0.1',int(port)),timeout=5): pass
    except TimeoutError:
        # Timeout is an observed bounded non-connection, not access-denied.
        network_outcome="bounded_timeout"
    except OSError as e:
        network_error=getattr(e,'winerror',None) or e.errno
        network_outcome="access_denied" if network_error==10013 else "other_error"
    checks['loopback_not_connected']=network_outcome in ("access_denied","bounded_timeout")
    stage="child_limit"
    try:
        child=subprocess.run([sys.executable,'-I','-c','pass'],capture_output=True,timeout=5)
        checks['extra_process_denied']=child.returncode!=0
    except OSError: checks['extra_process_denied']=True
    print(json.dumps({'checks':checks,'limits':limits,'network_error':network_error,'network_outcome':network_outcome}),flush=True)
    if not all(checks.values()): sys.exit(1)
except Exception as exc:
    print(json.dumps({'failure_stage':stage,'error_type':type(exc).__name__,
                      'windows_error':getattr(exc,'winerror',None) or getattr(exc,'errno',None)}),flush=True)
    sys.exit(1)
"""


OCR_DIAGNOSTIC = """
import base64,json,sys
stage="imports"
ancestor_depth=None
try:
    from pathlib import Path
    from runpy import run_path
    stage="native_job"
    directory=Path(__file__).parent
    run_path(str(directory/"worker_limits.py"))["apply_windows_job"]()
    stage="decode_payload"
    payload=json.loads(sys.stdin.buffer.read(8<<20))
    body=base64.b64decode(payload["body"],validate=True)
    stage="staged_data_integrity"
    root=Path(payload["data"]).absolute()
    worker=run_path(str(directory/"ocr_worker.py"))
    worker["checked_appcontainer_data"](root)
    stage="pillow_import"
    import PIL.Image
    if payload["kind"]=="pdf":
        stage="pdfium_import"
        import pypdfium2
    stage="tesserocr_import"
    import tesserocr
    stage="native_extraction"
    result=worker["run"](payload["kind"],body,payload["language"],root,payload.get("page"),staged_appcontainer=True)
    print(json.dumps({"diagnostic_native_result":result}),flush=True)
except Exception as exc:
    print(json.dumps({"failure_stage":stage,"ancestor_depth":ancestor_depth,
                      "error_type":type(exc).__name__,
                      "windows_error":getattr(exc,"winerror",None) or getattr(exc,"errno",None),
                      "object_index":getattr(exc,"object_index",None),"right":getattr(exc,"right",None),
                      "access_code":getattr(exc,"code",None)}),flush=True)
    sys.exit(1)
"""


def stage_runtime(source,destination):
    # Never ACL-grant the pre-existing setup-python installation. Copy only
    # named Python components; no environment, tokens, config or user folders.
    destination.mkdir()
    total=0
    paths=[source/"Lib",source/"DLLs",source/"python.exe"]
    paths.extend(p for p in source.glob("*.dll") if p.is_file())
    seen=set()
    for origin in paths:
        if origin in seen: continue
        seen.add(origin)
        assert origin.exists() and not origin.is_symlink()
        for path in ([origin] if origin.is_file() else origin.rglob("*")):
            if "__pycache__" in path.parts: continue
            stat=path.lstat()
            assert not path.is_symlink() and not getattr(stat,"st_file_attributes",0)&0x400
            target=destination/path.relative_to(source)
            if path.is_dir(): target.mkdir(parents=True,exist_ok=True);continue
            assert path.is_file() and stat.st_nlink>=1
            total+=stat.st_size
            assert total<=MAX_COPY
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(path,target)
    assert (destination/"python.exe").is_file()
    return total


def cleanup_profile(name):
    # Upstream graceful cleanup deletes the profile; a hard-killed launcher
    # cannot do it. This qualification owns this UUID only. Retry deletion
    # solely for that synthetic profile, never inspect or modify other profiles.
    userenv=ctypes.WinDLL("userenv",use_last_error=True)
    userenv.DeleteAppContainerProfile.argtypes=[ctypes.c_wchar_p]
    userenv.DeleteAppContainerProfile.restype=ctypes.c_long
    result=userenv.DeleteAppContainerProfile(name)&0xffffffff
    assert result in (0,0x80070490,0x80070002,0x80070003),f"profile cleanup failed {result}"


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("launcher",type=Path)
    parser.add_argument("public_tessdata",type=Path)
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    assert sys.platform=="win32","actual Windows only"
    launcher=args.launcher.resolve()
    data=checked_data(args.public_tessdata)
    source=Path(sys.base_prefix)
    repo=Path(__file__).resolve().parents[3]
    started=time.monotonic()
    with tempfile.TemporaryDirectory(prefix="cognitive-native-oss-") as tmp:
        root=Path(tmp)
        runtime=root/"python"
        staged=stage_runtime(source,runtime)
        work=root/"allowed"
        denied=root/"denied"
        work.mkdir();denied.mkdir()
        for name in ("file_parsers.py","ocr_worker.py","worker_limits.py"):
            shutil.copyfile(repo/"cognitive_os"/name,work/name)
        (work/"probe.py").write_text(PROBE,encoding="utf-8")
        (work/"ocr-diagnostic.py").write_text(OCR_DIAGNOSTIC,encoding="utf-8")
        allowed=work/"public.txt"; allowed.write_bytes(b"public synthetic probe")
        forbidden=denied/"canary.txt"; forbidden.write_bytes(b"private synthetic canary")
        assert allowed.read_bytes() and forbidden.read_bytes()
        copied_data=work/"traineddata"
        shutil.copytree(data,copied_data)
        checked_data(copied_data)
        # Only native-required system variables, synthetic cwd/temp paths.
        env={name:os.environ[name] for name in ("LOCALAPPDATA","SystemRoot","WINDIR") if name in os.environ}
        assert "LOCALAPPDATA" in env and "SystemRoot" in env
        env|={"HOME":str(work),"TEMP":str(work),"TMP":str(work),
              "PATH":str(Path(env["SystemRoot"])/"System32"),
              "OMP_THREAD_LIMIT":"2","OMP_NUM_THREADS":"2"}
        calls=[]
        def call(script,*argv,payload=b"",limit=2_000_000,reject=False):
            profile="CognitiveOS.OSS."+uuid.uuid4().hex
            grants=root/(profile+".txt")
            # Narrow disjoint grants. Actual root-grant+descendant-deny
            # negative on Windows rejected that broader policy.
            grants.write_text(f"deny\t{denied}\nread\t{runtime}\nread\t{work}\n",encoding="utf-8")
            caged=root/(profile+".report")
            try:
                result=run_worker([str(launcher),profile,str(grants),"--probe-report",str(caged),"--",str(runtime/"python.exe"),
                                   "-I","-B",str(work/script),*map(str,argv)],
                                  input=payload,cwd=work,env=env,timeout=60,stdout_limit=limit)
                pre_resume_caged=caged.exists() and caged.read_text().splitlines()[0]=="caged=1"
                try: value=json.loads(result.stdout)
                except (ValueError,UnicodeError): value=None
                if reject:
                    assert pre_resume_caged and result.returncode!=0 and not result.stdout and not grants.exists(), (
                        "expected fail-closed native rejection with complete launcher cleanup")
                    return None
                if result.returncode!=0:
                    if script in ("probe.py","ocr-diagnostic.py") and isinstance(value,dict):
                        print(json.dumps({"synthetic_probe_failure":value,"pre_resume_caged":pre_resume_caged}))
                    else:
                        print(json.dumps({"synthetic_worker_failure":script,"pre_resume_caged":pre_resume_caged,
                                          "exit_code":result.returncode,"stdout_bytes":len(result.stdout)}))
                    # The input/workers are public synthetic only. On an
                    # empty stdout result, repeat with bounded merged pipes
                    # to learn the fixed upstream stage/error, never print raw.
                    if value is None:
                        diagnose(script,argv,payload)
                    raise AssertionError(f"{script}: native launcher/worker exit {result.returncode}")
                assert pre_resume_caged,"upstream pre-resume job proof missing"
                assert value is not None and not grants.exists(),"missing output or grants cleanup"
                calls.append(script)
                return value
            finally:
                cleanup_profile(profile)
                if grants.exists():grants.unlink()
                if caged.exists():caged.unlink()
        def diagnose(script,argv,payload):
            profile="CognitiveOS.Diag."+uuid.uuid4().hex
            grant=root/(profile+".txt")
            grant.write_text(f"deny\t{denied}\nread\t{runtime}\nread\t{work}\n",encoding="utf-8")
            # A separate trusted helper duplicates stdout as stderr solely
            # for this synthetic diagnostic; outer transport caps merged output.
            code="import subprocess,sys; p=subprocess.run(sys.argv[1:],stdin=sys.stdin,stdout=sys.stdout,stderr=sys.stdout,timeout=45,close_fds=True); raise SystemExit(p.returncode)"
            try:
                res=run_worker([sys.executable,"-I","-c",code,str(launcher),profile,str(grant),"--",
                                str(runtime/"python.exe"),"-I","-B",str(work/script),*map(str,argv)],
                               input=payload,cwd=work,env=env,timeout=60,stdout_limit=65536)
                raw=res.stdout.decode("utf-8",errors="replace")
                print(json.dumps({"synthetic_diagnostic_exit":res.returncode,
                    "numeric_codes":re.findall(r"(?:code|error)[: =]+(\d+)",raw,flags=re.I)[:10],
                    "known_stages":[stage for stage in ("CreateProcessW","AssignProcessToJobObject","CreateAppContainerProfile",
                        "granting directory access","Fatal Python error","ModuleNotFoundError","PermissionError","OSError",
                        "LOCALAPPDATA","ImportError","init_fs_encoding") if stage in raw]}))
            finally:
                cleanup_profile(profile)
                if grant.exists():grant.unlink()
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1",0));listener.listen(4)
            port=listener.getsockname()[1]
            with socket.create_connection(("127.0.0.1",port),timeout=2):
                peer,_=listener.accept();peer.close()
            access=call("probe.py",allowed,forbidden,port)
            # Parent positive connection was accepted. No other TCP handshake
            # may have reached the listener while the AppContainer ran.
            unexpected=bool(select.select([listener],[],[],0)[0])
            assert not unexpected,"unexpected child connection reached public synthetic listener"
        assert all(access["checks"].values()),access
        assert allowed.read_bytes()==b"public synthetic probe" and forbidden.read_bytes()==b"private synthetic canary"
        # Reuse the existing same five-document fixture and format pins.
        # Source fixture directory is outside the AppContainer read grants;
        # only explicitly selected bounded document bytes enter its stdin.
        from cognitive_os.butler.file_fixture import create_fixture
        fixture_root=root/"fixture-lab"
        fixture_root.mkdir()
        vault,_,_=create_fixture(fixture_root,office=True)
        vault.close()
        parser_cases=[]
        for name in ("notes.txt","ledger.csv","invoice.pdf","memo.docx","inventory.xlsx"):
            path=fixture_root/"source"/name
            kind=path.suffix[1:]
            body=path.read_bytes()
            payload=json.dumps({"kind":kind,"body":base64.b64encode(body).decode()}).encode()
            actual=call("file_parsers.py","--worker",payload=payload)
            direct=file_parsers.worker_extract(kind,body)
            assert actual==direct and actual
            parser_cases.append({"format":kind,"direct_equal":True,"units":len(actual)})
            if kind=="xlsx": assert "HIDDEN-FIXTURE-CANARY" not in json.dumps(actual)
        # Validate the actual Ship entry, not only the raw native launcher.
        # No existing host paths are granted; payloads are the fixtures above.
        from cognitive_os import windows_documents as bridge
        from cognitive_os.ship import instance_config
        from cognitive_os.vault_cli import opened
        from cognitive_os.remote_access import RemoteAccess, Denied
        from cognitive_os.vault_candidate import hashfile, put
        from types import SimpleNamespace
        config=instance_config(root/"ship-synthetic")
        digest=hashfile(launcher)
        assert bridge.UPSTREAM==UPSTREAM
        fingerprint=bridge.qualify(launcher,digest)
        put(bridge.setting(config),json.dumps(dict(launcher=str(launcher),sha256=digest,revision=UPSTREAM,runtime=fingerprint)).encode())
        with opened(config) as scoped:
            scoped.ingest('existing-batch','remote-test',fixture_root/'source')
            files={e['path']:e['occurrence'] for e in scoped.manifest('existing-batch')[0]['entries']}
        selected=[['existing-batch',files[k]] for k in ('invoice.pdf','memo.docx','inventory.xlsx')]
        def remote_search(role):
            return RemoteAccess.vault(SimpleNamespace(instance=config),role,'vaultSearchContent',
                                      {'selection':selected,'query':'invoice total'})
        result=remote_search('test')
        assert result['matched_units']==1 and result['hits'][0]['location']=={'page':2}
        assert result['hits'][0]['occurrence']==files['invoice.pdf'] and 'history_head' not in result
        try:remote_search('personal')
        except Denied:pass
        else:raise AssertionError("foreign scope accepted")
        bridge.setting(config).unlink()
        try:remote_search('test')
        except Denied:pass
        else:raise AssertionError("isolation fallback after revocation")
        # Every supported OCR language and raster type, plus distinct scanned
        # PDF pages. Evidence comparison is not a truth/transcription claim.
        from PIL import Image
        from pypdf import PdfReader
        import io
        rasters={}
        images=[]
        for lang in ("eng","jpn","chi_sim"):
            fixture=json.loads((repo/"docs"/"evidence"/"ocr"/(lang+"-synthetic-fixture.json")).read_text(encoding="utf-8"))
            png=base64.b64decode(fixture["data_base64"],validate=True)
            rasters[lang]=png
            with Image.open(io.BytesIO(png)) as image: images.append(image.convert("RGB"))
        output=io.BytesIO()
        images[0].save(output,"PDF",save_all=True,append_images=images[1:],resolution=144)
        pdf=output.getvalue()
        assert len(PdfReader(io.BytesIO(pdf)).pages)==3 and all(not p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages)
        buffer=io.BytesIO()
        images[0].save(buffer,"JPEG",quality=85)
        jpeg=buffer.getvalue()
        def ocr_payload(kind,body,lang,page=None):
            return json.dumps({"kind":kind,"body":base64.b64encode(body).decode(),
                               "language":lang,"data":str(copied_data),"page":page,
                               "staged_appcontainer":True}).encode("ascii")
        ocr_cases=[]
        examples=[("png",rasters[lang],lang,None) for lang in rasters]
        examples += [("jpg",jpeg,"eng",None)]
        examples += [("pdf",pdf,lang,i) for i,lang in enumerate(rasters,1)]
        for kind,body,lang,page in examples:
            payload=ocr_payload(kind,body,lang,page)
            diagnostic=None
            if lang=="eng" and kind in ("png","pdf"):
                diagnostic=call("ocr-diagnostic.py",payload=payload,limit=1<<20)["diagnostic_native_result"]
            actual=call("ocr_worker.py","--worker",payload=payload,limit=1<<20)
            file_ocr.validate_response(actual,kind,page)
            direct=file_ocr.worker_extract(kind,body,lang,data,page=page)
            assert actual==direct and actual["lines"]
            if diagnostic is not None: assert actual==diagnostic
            ocr_cases.append({"format":kind,"language":lang,"page":page,"direct_equal":True,"lines":len(actual["lines"])})
        negatives=[]
        bad=b"not a document"
        malformed=json.dumps({"kind":"xlsx","body":base64.b64encode(bad).decode()}).encode()
        try: file_parsers.worker_extract("xlsx",bad)
        except ValueError: pass
        else: raise AssertionError("invalid office file accepted by direct worker")
        call("file_parsers.py","--worker",payload=malformed,reject=True)
        negatives.append("malformed_xlsx")
        for kind,body,lang,page,label in (("png",bad,"eng",None,"malformed_png"),
                                          ("pdf",pdf,"eng",4,"unavailable_pdf_page")):
            try: file_ocr.worker_extract(kind,body,lang,data,page=page)
            except ValueError: pass
            else: raise AssertionError("invalid OCR input accepted by direct worker")
            call("ocr_worker.py","--worker",payload=ocr_payload(kind,body,lang,page),limit=1<<20,reject=True)
            negatives.append(label)
        report={"synthetic":True,"ship_remote_scoped_parser":True,"upstream_revision":UPSTREAM,"native_worker_calls":calls,
                "token_acl_network_job_checks":access["checks"],"worker_limits":access["limits"],
                "network_outcome":access["network_outcome"],"network_error":access["network_error"],
                "parent_positive_accept":True,"unexpected_loopback_connection":False,
                "direct_parser_equal":True,"direct_raster_ocr_equal":True,"direct_pdf_ocr_equal":True,
                "actual_parser_cases":parser_cases,"actual_ocr_cases":ocr_cases,
                "native_negative_cases":negatives,
                "public_data_revision":REVISION,"staged_runtime_bytes":staged,
                "elapsed_seconds":round(time.monotonic()-started,3),
                "production_default_enabled":False}
    result=json.dumps(report,indent=2)+"\n"
    if args.output: args.output.write_text(result,encoding="utf-8")
    print(result,end="")


if __name__=="__main__":
    main()
