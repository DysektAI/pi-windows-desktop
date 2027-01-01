@echo off
for /f "delims=" %%I in ('where python.exe 2^>nul') do (
    if exist "%%~dpIpythonw.exe" (
        start "" "%%~dpIpythonw.exe" "%~dp0app.py"
        exit /b
    )
)
where pyw.exe >nul 2>nul
if not errorlevel 1 (
    start "" pyw.exe -3 "%~dp0app.py"
    exit /b
)
echo Python was not found. Open app.py using your installed Python interpreter.
pause
