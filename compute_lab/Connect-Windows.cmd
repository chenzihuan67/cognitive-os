@echo off
setlocal DisableDelayedExpansion
set "COS_SELF=%~f0"
cd /d "%SystemRoot%\System32" || exit /b 1
set "COS_MODE=--install"
if /i "%~1"=="--disable" set "COS_MODE=--disable"
if /i "%~1"=="--resume" set "COS_MODE=--resume"
if /i "%~1"=="--smoke" set "COS_MODE=--smoke"
echo Cognitive OS - Personal Windows test bridge
echo Fixed tests only. Public result codes on your GitHub. No cloud model charges.
if "%COS_MODE%"=="--install" echo Adds a visible current-user sign-in launcher. Close with Ctrl+C.
set "PYTHON=py -3"
where py.exe >nul 2>nul
if errorlevel 1 set "PYTHON=python"
set "COS_SHA=95f0fa3e914bff9cc2a4f412a7c9f6109ff7e2cafbcda95146d5efb0aac07278"
set "COS_API=https://api.github.com/repos/chenzihuan67/cognitive-os/git/blobs/eecb79f2e82e045dfefc07bef7f220cb9a90791d"
%PYTHON% -I -B -u -c "import os,sys,ctypes,tempfile,hashlib,io,zipfile,urllib.request,runpy;from pathlib import Path; e=os.environ; mode=e['COS_MODE']; test=mode=='--smoke'; assert sys.version_info[:2]>=(3,11),'Python 3.11+ required'; assert test or not ctypes.windll.shell32.IsUserAnAdmin(),'Use a non-admin personal session'; scratch=tempfile.TemporaryDirectory() if test else None; b=Path(scratch.name if test else e['LOCALAPPDATA']).resolve(strict=True)/'CognitiveOS-TestRelay-v1'; assert b.resolve()==b; b.mkdir(parents=True,exist_ok=True); f=b/'windows-v2.zip'; assert f.resolve()==f; print('Checking pinned package...'); req=urllib.request.Request(e['COS_API'],headers={'Accept':'application/vnd.github.raw+json'}); src=f if f.exists() else Path(e['COS_SELF']).resolve(strict=True).with_name('Windows-Bridge-v2.zip'); assert src.resolve()==src and not src.is_symlink(); assert not src.exists() or (src.is_file() and src.stat().st_size<800000); data=src.read_bytes() if src.exists() else urllib.request.urlopen(req,timeout=75).read(800000); assert hashlib.sha256(data).hexdigest()==e['COS_SHA'],'Checksum mismatch. Nothing executed.'; z=zipfile.ZipFile(io.BytesIO(data)); target=b/'bridge-v2'; assert target.resolve()==target; temp=tempfile.TemporaryDirectory(dir=b); stage=Path(temp.name)/'pkg'; target.exists() or (z.extractall(stage),stage.rename(target)); assert {p.relative_to(target).as_posix() for p in target.rglob('*') if p.is_file()}==set(z.namelist()); assert all((target/k).resolve()==target/k and (target/k).read_bytes()==z.read(k) for k in z.namelist()),'Existing package differs'; f.exists() or f.write_bytes(data); temp.cleanup(); sys.argv=['bridge',mode,e['COS_SELF']]; sys.path.insert(0,str(target));runpy.run_module('compute_lab.home_boot',run_name='__main__')"
set "RESULT=%ERRORLEVEL%"
if "%COS_MODE%"=="--smoke" exit /b %RESULT%
if "%COS_MODE%"=="--install" if not "%RESULT%"=="0" (
 echo Stopped safely. Check Python 3.11+, personal GitHub login and the displayed stage.
 pause
)
exit /b %RESULT%
