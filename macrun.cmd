@echo off
rem Opens the macrun window (drop a Mac app on it). Usage: macrun.cmd [file]
start "" "%~dp0node_modules\electron\dist\electron.exe" "%~dp0." %*
