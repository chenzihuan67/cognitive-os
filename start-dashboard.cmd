@echo off
setlocal
cd /d "%~dp0"
py -3 -m cognitive_os.cli dashboard "..\..\Instances\personal\instance.toml" --root "..\.." --disk C:/ --disk D:/ --disk E:/ --open
if errorlevel 1 pause
