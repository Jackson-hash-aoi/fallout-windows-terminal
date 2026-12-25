@echo off
rem Prepares everything: Python packages, private game folders, Terminal profiles.
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    py -3 -m venv .venv 2>nul || python -m venv .venv || goto failed
)
.venv\Scripts\python.exe -m pip install --quiet --disable-pip-version-check -r requirements.txt || goto failed
.venv\Scripts\python.exe setup_games.py || goto failed
echo.
echo Done. Start a game with play-fallout1.cmd or play-fallout2.cmd.
exit /b 0

:failed
echo.
echo Setup did not finish. See the message above.
exit /b 1
