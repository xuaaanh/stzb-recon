@echo off
call "%~dp0run.bat" web --replay state/probe --port 8779 %*
