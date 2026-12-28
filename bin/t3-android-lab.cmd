@echo off
rem Windows entry point. "python" can open the Microsoft Store, so prefer the py launcher.
where /q py
if errorlevel 1 (python "%~dp0t3-android-lab" %*) else (py -3 "%~dp0t3-android-lab" %*)
exit /b %errorlevel%
