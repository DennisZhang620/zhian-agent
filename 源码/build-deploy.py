# -*- coding: utf-8 -*-
"""把 server/ + zhian-login/ + assets-lib/ + zhian.db 组装成一个可直接发布的目录。

云端发布要求：一个目录、一个 HTTP 端口、app.py 与 zhian-login 同层。
本脚本只做「复制到一个干净目录」，不删除任何已有目录；重跑会覆盖同名文件。

用法：
    python build-deploy.py            # 组装到 zhian/deploy-site/
    python build-deploy.py 输出目录
"""
import os
import shutil
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

ROOT = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(ROOT, "server")
OUT = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(ROOT, "deploy-site")

# 需要随应用一起上传的文件（相对 server/）
FILES = ["app.py", "requirements.txt", "config.local.json", "zhian.db"]
# 需要整目录复制的
DIRS = [
    (os.path.join(SERVER, "assets-lib"), os.path.join(OUT, "assets-lib")),
    (os.path.join(ROOT, "zhian-login"), os.path.join(OUT, "zhian-login")),
]


def say(msg):
    print(msg, flush=True)


def main():
    if not os.path.isdir(SERVER):
        say("找不到 server 目录：" + SERVER)
        return 1
    os.makedirs(OUT, exist_ok=True)
    say("输出目录：" + OUT)

    for name in FILES:
        src = os.path.join(SERVER, name)
        if not os.path.exists(src):
            say("跳过（不存在）：" + name)
            continue
        shutil.copy2(src, os.path.join(OUT, name))
        say("  复制 %-20s %8.1f MB" % (name, os.path.getsize(src) / 1048576))

    for src, dst in DIRS:
        if not os.path.isdir(src):
            say("跳过（不存在）：" + src)
            continue
        t0 = time.time()
        shutil.copytree(src, dst, dirs_exist_ok=True)
        n = sum(len(f) for _, _, f in os.walk(dst))
        size = sum(os.path.getsize(os.path.join(r, f))
                   for r, _, fs in os.walk(dst) for f in fs) / 1048576
        say("  复制 %-20s %5d 个文件 %8.1f MB  %.1fs"
            % (os.path.basename(dst) + "/", n, size, time.time() - t0))

    total = sum(os.path.getsize(os.path.join(r, f))
                for r, _, fs in os.walk(OUT) for f in fs) / 1048576
    say("")
    say("组装完成，合计 %.1f MB" % total)
    say("本地试跑：cd \"%s\" && python app.py 8899" % OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
