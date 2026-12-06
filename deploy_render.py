#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Đưa "Tin Nhanh Chính Thống" lên mạng MIỄN PHÍ để mở bằng điện thoại, không cần bật máy tính.

  * Mã nguồn được đưa lên một kho GitHub công khai (github.com/<tài-khoản>/tin-nhanh).
  * Render (render.com, gói Free, không cần thẻ, máy chủ Singapore) dựng và chạy ứng dụng
    từ kho đó, cho đường link dạng https://tin-nhanh.onrender.com.

Chạy:   python deploy_render.py        (hoặc bấm đúp dua-len-mang.bat)

  - Lần đầu: cửa sổ đăng nhập GitHub sẽ hiện ra (Git Credential Manager của Windows).
    Chưa có tài khoản thì bấm "Sign up" để tạo. Sau đó công cụ mở trang Render để bấm
    "Deploy Blueprint".
  - Những lần sau (đã sửa mã hoặc sources.json): chạy lại, Render tự cập nhật sau vài phút.

Công cụ không in ra và không tự lưu mật khẩu hay token: việc đăng nhập do Git Credential
Manager đảm nhận, giống như khi dùng lệnh git bình thường.
"""
import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import webbrowser

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

API = "https://api.github.com"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FILES = [
    "README.md", "Dockerfile", "render.yaml", ".gitignore", ".dockerignore",
    "server.py", "sources.json", "start.bat", "deploy_render.py", "dua-len-mang.bat",
    "public/index.html", "public/app.js", "public/style.css",
    "public/icon.svg", "public/manifest.webmanifest",
]
GIT_ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0")
CRED = {"protocol": "https", "host": "github.com"}


def git(args, cwd=None, input_text=None, check=True):
    try:
        r = subprocess.run(["git"] + args, cwd=cwd, input=input_text, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", env=GIT_ENV)
    except FileNotFoundError:
        sys.exit("Chưa cài Git. Tải tại https://git-scm.com/download/win rồi chạy lại.")
    if check and r.returncode != 0:
        sys.exit("Lệnh git %s thất bại:\n%s" % (args[0], (r.stderr or r.stdout)[-800:]))
    return r


def gh(method, path, token, body=None):
    headers = {
        "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "tin-nhanh-deploy/1.0", "Authorization": "Bearer " + token,
    }
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(API + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    except urllib.error.URLError as e:
        sys.exit("Không kết nối được GitHub: %s" % e.reason)
    try:
        return status, json.loads(raw or b"null")
    except ValueError:
        return status, {"message": raw[:300].decode("utf-8", "replace")}


def cred_text(d):
    return "".join("%s=%s\n" % kv for kv in d.items()) + "\n"


def github_login():
    """Lấy thông tin đăng nhập GitHub từ Git Credential Manager (hiện cửa sổ đăng nhập nếu cần)."""
    for _ in range(2):
        print("Đang đăng nhập GitHub... nếu có cửa sổ hoặc trang đăng nhập hiện ra, hãy đăng nhập ở đó.")
        r = git(["credential", "fill"], input_text=cred_text(CRED), check=False)
        data = dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line)
        token = data.get("password")
        if r.returncode != 0 or not token:
            sys.exit("Chưa đăng nhập được GitHub.\n%s" % (r.stderr or "").strip()[-500:])
        status, me = gh("GET", "/user", token)
        if status == 200 and isinstance(me, dict) and me.get("login"):
            git(["credential", "approve"], input_text=cred_text(data), check=False)
            return token, me
        git(["credential", "reject"], input_text=cred_text(data), check=False)
        print("Thông tin đăng nhập đã lưu không còn hiệu lực, thử đăng nhập lại...")
    sys.exit("Không đăng nhập được GitHub.")


def ensure_repo(token, login, name):
    status, repo = gh("GET", "/repos/%s/%s" % (login, name), token)
    if status == 200:
        print("Kho github.com/%s/%s đã có, sẽ cập nhật." % (login, name))
        return repo
    if status != 404:
        sys.exit("Không kiểm tra được kho (HTTP %d): %s" % (status, (repo or {}).get("message")))
    status, repo = gh("POST", "/user/repos", token, {
        "name": name, "private": False, "has_issues": False, "has_wiki": False, "has_projects": False,
        "description": "Tin Nhanh Chính Thống - tin trong và ngoài nước từ nguồn báo chí chính thống",
    })
    if status != 201:
        sys.exit("Không tạo được kho (HTTP %d): %s" % (status, (repo or {}).get("message")))
    print("Đã tạo kho mới github.com/%s/%s." % (login, name))
    return repo


def _force_remove(func, path, *_):
    os.chmod(path, stat.S_IWRITE)  # tệp trong .git là chỉ-đọc trên Windows
    func(path)


def stage_and_commit(login, user_id):
    tmp = tempfile.mkdtemp(prefix="tin-nhanh-")
    for rel in FILES:
        dst = os.path.join(tmp, *rel.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(os.path.join(BASE_DIR, *rel.split("/")), dst)
    ident = ["-c", "user.name=%s" % login,
             "-c", "user.email=%s+%s@users.noreply.github.com" % (user_id, login),
             "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false"]
    git(["init", "-q", "-b", "main"], cwd=tmp)
    git(ident + ["add", "-A"], cwd=tmp)
    git(ident + ["commit", "-q", "-m", "Cập nhật Tin Nhanh Chính Thống"], cwd=tmp)
    return tmp


def cleanup(path):
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_force_remove)
    else:
        shutil.rmtree(path, onerror=_force_remove)


def ask_yes(prompt):
    return input(prompt).strip().lower() in ("c", "co", "có", "y", "yes")


def main():
    ap = argparse.ArgumentParser(description="Đưa Tin Nhanh Chính Thống lên GitHub + Render (miễn phí)")
    ap.add_argument("--repo", default="tin-nhanh", help="tên kho GitHub (mặc định: tin-nhanh)")
    ap.add_argument("--dry-run", action="store_true", help="chỉ chuẩn bị và kiểm tra tệp, không gửi gì lên mạng")
    args = ap.parse_args()

    missing = [f for f in FILES if not os.path.isfile(os.path.join(BASE_DIR, *f.split("/")))]
    if missing:
        sys.exit("Thiếu tệp: %s" % ", ".join(missing))

    if args.dry_run:
        tmp = stage_and_commit("kiem-tra", 0)
        try:
            listed = git(["ls-files"], cwd=tmp).stdout.split()
            print("Chạy thử xong: đã chuẩn bị %d tệp trong một commit, chưa gửi gì lên mạng." % len(listed))
            for f in listed:
                print("  -", f)
        finally:
            cleanup(tmp)
        return

    token, me = github_login()
    login = me["login"]
    print("Tài khoản GitHub: %s" % login)
    print("Mã nguồn sẽ được đưa lên kho CÔNG KHAI: https://github.com/%s/%s" % (login, args.repo))
    print("(Kho chỉ chứa mã của ứng dụng, không có mật khẩu hay dữ liệu cá nhân.)")
    if not ask_yes("Tiếp tục? (c = có / k = không): "):
        sys.exit("Đã hủy, chưa thay đổi gì.")

    ensure_repo(token, login, args.repo)
    tmp = stage_and_commit(login, me.get("id", 0))
    try:
        print("Đang đẩy mã lên GitHub...")
        r = git(["push", "--force", "-q", "https://github.com/%s/%s.git" % (login, args.repo), "main"],
                cwd=tmp, check=False)
        if r.returncode != 0:
            sys.exit("Đẩy mã lên GitHub thất bại:\n%s" % (r.stderr or r.stdout)[-800:])
    finally:
        cleanup(tmp)
    print("Đã đưa mã lên https://github.com/%s/%s" % (login, args.repo))

    deploy = "https://render.com/deploy?repo=https://github.com/%s/%s" % (login, args.repo)
    print()
    print("=" * 68)
    if ask_yes("Đây có phải LẦN ĐẦU đưa lên Render không? (c = có / k = không): "):
        print()
        print("Bước cuối trên Render (đang mở trong trình duyệt):")
        print("  1. Đăng nhập Render (chọn 'GitHub' cho nhanh). Không cần thẻ ngân hàng.")
        print("  2. Kiểm tra gói là 'Free', bấm 'Deploy Blueprint' (hoặc 'Apply').")
        print("  3. Đợi 3-5 phút. Đường link hiện ở trang dịch vụ 'tin-nhanh',")
        print("     dạng https://tin-nhanh.onrender.com (có thể kèm vài ký tự nếu tên đã có người dùng).")
        print()
        print("Nếu trình duyệt không tự mở, hãy mở: %s" % deploy)
        webbrowser.open(deploy)
    else:
        print("Render sẽ tự nhận bản mới và cập nhật ứng dụng sau khoảng 3-5 phút.")
        print("Đường link giữ nguyên như cũ.")
    print()
    print("Mẹo: mở link trên điện thoại rồi chọn 'Thêm vào màn hình chính' để dùng như ứng dụng.")
    print("=" * 68)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nĐã hủy.")
