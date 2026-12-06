@echo off
chcp 65001 >nul
title Tin Nhanh Chinh Thong
cd /d "%~dp0"
where python >nul 2>nul && (python server.py %* & goto :end)
where py >nul 2>nul && (py -3 server.py %* & goto :end)
echo Khong tim thay Python 3. Hay cai Python tu https://www.python.org/downloads/ roi chay lai.
:end
pause
