@echo off
rem MatogeDerive launcher for Windows (ASCII only: avoids code page issues)
rem
rem NOTE: Windows does not allow a custom icon on .bat files - Explorer always
rem shows the cmd/gear icon. For a launcher with the app icon, double-click
rem "MatogeDerive.lnk" in this folder instead (same target, icon = assets\icon\app.ico).
rem This .bat stays as the fallback for machines without PySide6.
set "PY=C:\Users\lulu\AppData\Local\Programs\Python\Python312\python.exe"
set "PYW=C:\Users\lulu\AppData\Local\Programs\Python\Python312\pythonw.exe"
set "DIR=%~dp0"
if not exist "%PY%" goto nopython
"%PY%" -c "import PySide6" >nul 2>nul
if errorlevel 1 goto nopyside
start "" "%PYW%" "%DIR%derive_app.py"
exit /b 0

:nopyside
echo PySide6 not installed, falling back to the tkinter UI.
echo Install it with: "%PY%" -m pip install PySide6
start "" "%PYW%" "%DIR%derive_gui.py"
exit /b 0

:nopython
echo System Python not found: %PY%
echo Edit this launcher and point PY / PYW to a python that has PySide6.
pause
exit /b 1
