@echo off
setlocal EnableDelayedExpansion
chcp 65001 >nul
title GameLink Pro v2.1 - PC Gaming Receiver
cd /d "%~dp0"

set "PYEXE="

if not exist "python_path.txt" goto :SCAN_PATH
set /p SAVED_PY=<"python_path.txt"
set "SAVED_PY=!SAVED_PY:"=!"
call :CHECK_PY "!SAVED_PY!"
if defined PYEXE goto :RUN_APP

:SCAN_PATH
for /f "delims=" %%P in ('where python 2^>nul') do (
    echo %%P | find /i "WindowsApps" >nul
    if errorlevel 1 (
        if not defined PYEXE call :CHECK_PY "%%P"
    )
)
if defined PYEXE goto :RUN_APP

echo Dang tu dong tim Python Portable tren may...
for %%F in (
    "%~dp0python\python.exe"
    "%~dp0..\python\python.exe"
    "%~dp0..\..\python\python.exe"
) do (
    if not defined PYEXE call :CHECK_PY "%%~fF"
)
if defined PYEXE goto :RUN_APP

for /d %%D in ("D:\*python*" "D:\Minh\*python*" "%~dp0..\*python*" "%~dp0..\..\*python*" "%LOCALAPPDATA%\Programs\Python\Python3*" "C:\Python3*") do (
    if not defined PYEXE call :CHECK_PY "%%~D\python.exe"
    if not defined PYEXE (
        for /d %%S in ("%%~D\*") do (
            if not defined PYEXE call :CHECK_PY "%%~S\python.exe"
        )
    )
)
if defined PYEXE goto :RUN_APP

:ASK_PYTHON
echo.
echo ============================================================
echo   CHUA TIM THAY PYTHON THAT TREN MAY
echo ============================================================
echo Hay KEO THA file "python.exe" trong thu muc Python Portable cua ban
echo vao cua so den nay roi bam Enter - chi can lam 1 lan duy nhat:
echo.
set "USER_PY="
set /p USER_PY=Duong dan python.exe: 
set "USER_PY=!USER_PY:"=!"
call :CHECK_PY "!USER_PY!"
if defined PYEXE (
    >"python_path.txt" echo !PYEXE!
    goto :RUN_APP
)
echo.
echo [LOI] File nay khong phai python.exe hop le hoac khong ton tai!
goto :ASK_PYTHON

:CHECK_PY
set "CANDIDATE=%~1"
if not exist "%CANDIDATE%" goto :EOF
"%CANDIDATE%" -c "import asyncio; print('OK')" 2>nul | find "OK" >nul
if not errorlevel 1 set "PYEXE=%CANDIDATE%"
goto :EOF

:RUN_APP
echo.
echo Dang mo GameLink Pro v2.1 bang:
echo "%PYEXE%"
echo.
"%PYEXE%" "GameLinkPC.py"
echo.
echo ============================================================
echo   GameLink Pro da dung. Nhan phim bat ky de dong cua so.
echo ============================================================
pause
exit /b 0
