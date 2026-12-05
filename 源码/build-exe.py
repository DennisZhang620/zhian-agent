# -*- coding: utf-8 -*-
"""把「知安课程智能体」打包成 Windows 文件夹版 exe（onedir）。

产物：zhian/dist/知安课程智能体/
    知安课程智能体.exe        双击启动，浏览器自动打开 http://127.0.0.1:8787
    zhian-login/              前端静态页（可直接改样式）
    assets-lib/               课程资料（14 份，约 164MB）
    zhian.db                  演示数据库（学生/班级/作业/学情都在里面）
    使用说明.txt

说明：
  · 只打包 Python 运行时与依赖，前端/资料/数据库以同目录文件夹形式随行，
    这样换资料、换数据库、改配置都不用重新打包；
  · config.local.json 默认打进 exe（首次即可用大模型）；在 exe 同级放一份同名文件会优先生效；
  · 用法：python build-exe.py        （已在 PATH 里的 python 需装好 flask/bcrypt/requests）
"""
import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(ROOT, "server")
APP_NAME = "知安课程智能体"
DIST = os.path.join(ROOT, "dist")
BUILD = os.path.join(ROOT, "build")
OUT = os.path.join(DIST, APP_NAME)


def say(msg):
    print("[打包] " + msg)


def run(cmd, **kw):
    return subprocess.run(cmd, check=False, **kw)


def ensure_pyinstaller():
    r = run([sys.executable, "-m", "PyInstaller", "--version"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if r.returncode == 0:
        say("PyInstaller " + r.stdout.strip())
        return
    say("未安装 PyInstaller，正在安装…")
    r = run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q",
             "pyinstaller"])
    if r.returncode != 0:
        say("PyInstaller 安装失败，请手动执行：python -m pip install pyinstaller")
        sys.exit(1)


def build():
    # 不删除任何已有目录：每次用新的工作目录，避免大批量删除（也方便回滚）
    stamp = time.strftime("%Y%m%d-%H%M%S")
    work = os.path.join(BUILD, "w_" + stamp)
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--onedir", "--console",
        "--name", APP_NAME,
        "--distpath", DIST,
        "--workpath", work,
        "--specpath", work,
        "--collect-all", "bcrypt",
        "--add-data", os.path.join(SERVER, "config.local.json") + os.pathsep + ".",
        os.path.join(SERVER, "app.py"),
    ]
    say("开始编译（首次约 1–3 分钟，请稍候）…")
    t0 = time.time()
    r = run(cmd, cwd=ROOT)
    if r.returncode != 0:
        say("编译失败，请把上面的报错发我。")
        sys.exit(1)
    say("编译完成，用时 %.1f 秒" % (time.time() - t0))


def copytree(src, dst):
    if not os.path.exists(src):
        say("跳过（不存在）：" + src)
        return
    # 覆盖写，不整体删除（保留用户可能替换过的文件，也不触发批量删除保护）
    shutil.copytree(src, dst, dirs_exist_ok=True)


README = """知安课程智能体 · 使用说明
==================================

一、启动
  1. 双击本文件夹里的「知安课程智能体.exe」
  2. 黑色命令行窗口就是服务本体，不要关闭；2 秒后浏览器会自动打开
     http://127.0.0.1:8787
  3. 用完后关闭这个命令行窗口即停止服务

二、演示账号
  学生：student@zhian.edu.cn
  教师：teacher@zhian.edu.cn
  密码：Zhian2026

三、这台文件夹里都有什么
  知安课程智能体.exe   服务程序（Python 运行时已内置，目标电脑无需安装 Python）
  zhian-login\\         前端页面（改样式可直接替换这里的文件）
  assets-lib\\          课程资料 14 份（约 164MB，检索与引用页码都来自这里）
  zhian.db             演示数据库（账号、班级、作业、作答、答疑都在里面）
  config.local.json    可选；放在这里会覆盖内置的大模型配置（换 Key 用）

四、常见问题
  · 提示端口被占用 / Address already in use
    说明已经有一个窗口在跑了，先关掉旧窗口再启动。
  · 提示 401 / 501、对话变成演示回复
    大模型 Key 失效或没有联网：检查 config.local.json 里的 llm_key。
  · 换一台电脑演示
    整个「知安课程智能体」文件夹一起拷走即可（不要只拷 exe）。
  · 想清空演示数据
    删除 zhian.db 后重新启动，会自动重建（含演示班级与 24 名学生）。
  · 浏览器打不开
    手动在地址栏输入 http://127.0.0.1:8787 ；仍不行请看命令行窗口里的报错。

五、数据与隐私
  · 本服务只监听本机 127.0.0.1，同一局域网的其他电脑访问不到。
  · 大模型 Key 只留在本机（内置在 exe 或同目录 config.local.json），不会下发给浏览器。
"""


def assemble():
    say("整理运行目录…")
    copytree(os.path.join(ROOT, "zhian-login"), os.path.join(OUT, "zhian-login"))
    copytree(os.path.join(SERVER, "assets-lib"), os.path.join(OUT, "assets-lib"))
    db_src = os.path.join(SERVER, "zhian.db")
    if os.path.exists(db_src):
        shutil.copy2(db_src, os.path.join(OUT, "zhian.db"))
    with open(os.path.join(OUT, "使用说明.txt"), "w", encoding="utf-8-sig") as f:
        f.write(README)
    # 备份一份配置到外面，方便用户改 Key（内置的那份仍然生效）
    cfg = os.path.join(SERVER, "config.local.json")
    if os.path.exists(cfg):
        shutil.copy2(cfg, os.path.join(OUT, "config.local.json"))


def size_of(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total / (1024 * 1024)


if __name__ == "__main__":
    print("=" * 60)
    print("  知安课程智能体 · 打包（文件夹版 exe）")
    print("  输出目录：" + OUT)
    print("=" * 60)
    ensure_pyinstaller()
    if os.path.isdir(OUT):
        alt = OUT + "-" + time.strftime("%H%M%S")
        say("已存在同名输出目录，本次输出到：" + alt)
        globals()["OUT"] = alt
    build()
    assemble()
    print("")
    print("=" * 60)
    print("  打包完成：%s（%.0f MB）" % (OUT, size_of(OUT)))
    print("  双击：%s" % os.path.join(OUT, APP_NAME + ".exe"))
    print("=" * 60)
