@echo off
chcp 65001 >nul
title Dua Tin Nhanh Chinh Thong len mang
cd /d "%~dp0"
echo Dua ung dung len mang MIEN PHI (GitHub + Render) de mo bang dien thoai.
echo Lan dau se can dang nhap GitHub va Render (khong can the ngan hang).
echo.
where python >nul 2>nul && (python deploy_render.py %* & goto :end)
where py >nul 2>nul && (py -3 deploy_render.py %* & goto :end)
echo Khong tim thay Python 3. Hay cai Python tu https://www.python.org/downloads/ roi chay lai.
:end
echo.
pause
