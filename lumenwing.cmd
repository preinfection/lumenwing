@echo off
rem Opens the Lumenwing window (drop a Mac app on it). Usage: lumenwing.cmd [file]
start "" "%~dp0node_modules\electron\dist\electron.exe" "%~dp0." %*
