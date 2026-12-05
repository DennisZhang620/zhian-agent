# -*- coding: utf-8 -*-
"""
把 zhian-login/ 打包成「零依赖离线演示版」：
  - CSS  -> <style>
  - JS   -> <script>
  - SVG  -> data URI
  - 页面互链改为中文文件名（登录.html / 注册.html）
输出：zhian/离线演示版/
用法：python build-standalone.py
"""
import base64
import io
import os
import re
import shutil

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "zhian-login")
OUT = os.path.join(ROOT, "离线演示版")

# 源文件名 -> 离线版文件名
# home.html 为合并后的唯一入口（登录 + 主界面），index.html 仅作兼容跳转
PAGES = {"home.html": "首页.html", "register.html": "注册.html", "index.html": "登录.html"}


def read_text(path):
    with io.open(path, encoding="utf-8") as f:
        return f.read()


def inline_css(html, name):
    css = read_text(os.path.join(SRC, "assets", name))
    pattern = re.compile(
        r'<link[^>]*rel="stylesheet"[^>]*href="assets/' + re.escape(name) + r'"[^>]*>'
    )
    return pattern.sub(lambda m: "<style>\n" + css + "\n</style>", html)


def inline_js(html, name):
    js = read_text(os.path.join(SRC, "assets", name))
    pattern = re.compile(r'<script[^>]*src="assets/' + re.escape(name) + r'"[^>]*>\s*</script>')
    return pattern.sub(lambda m: "<script>\n" + js + "\n</script>", html)


def inline_globe(html):
    svg_path = os.path.join(SRC, "assets", "globe.svg")
    with open(svg_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("ascii")
    uri = "data:image/svg+xml;base64," + b64
    return html.replace('src="assets/globe.svg"', 'src="%s"' % uri)


def rewrite_links(html):
    # 页面互链（含 JS 里拼的 location.href 字符串）
    html = html.replace("register.html", PAGES["register.html"])
    html = html.replace("home.html", PAGES["home.html"])
    html = html.replace("index.html", PAGES["index.html"])
    return html


def build_page(src_name):
    html = read_text(os.path.join(SRC, src_name))
    html = inline_css(html, "theme.css")
    html = inline_css(html, "auth.css")
    html = inline_css(html, "home.css")
    html = inline_css(html, "workspace.css")
    html = inline_js(html, "config.js")
    html = inline_js(html, "store.js")
    html = inline_js(html, "ui.js")
    html = inline_js(html, "gate.js")
    html = inline_js(html, "home.js")
    html = inline_js(html, "workspace.js")
    html = inline_globe(html)
    html = rewrite_links(html)

    leftover = re.findall(r'(?:src|href)="assets/[^"]+"', html)
    if leftover:
        raise SystemExit("仍有未内联的外部引用：%s（%s）" % (leftover, src_name))
    is_stub = 'http-equiv="refresh"' in html
    if not is_stub and ("<style>" not in html or len(re.findall(r"<script>", html)) < 4):
        raise SystemExit("内联结果异常：%s" % src_name)
    return html


def main():
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)

    for src_name, out_name in PAGES.items():
        html = build_page(src_name)
        path = os.path.join(OUT, out_name)
        with io.open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(html)
        print("%-14s -> %-12s %6.1f KB" % (src_name, out_name, os.path.getsize(path) / 1024.0))

    readme = (
        "知安课程智能体 · 参赛演示离线版\n"
        "================================\n\n"
        "使用方法：双击「首页.html」即可，无需联网、无需安装任何软件。\n"
        "未登录时显示登录界面，登录成功后在同一页进入主界面；学生进学生端、教师进教师端。\n"
        "主界面右上角的时钟图标可查看并搜索聊天记录；「登录.html」会自动跳转到首页。\n\n"
        "演示账号（点击登录页底部「演示账号」一行可自动填入）：\n"
        "  学生：student@zhian.edu.cn / Zhian2026\n"
        "  教师：teacher@zhian.edu.cn / Zhian2026\n\n"
        "注意：\n"
        "1. 三个网页文件必须放在同一个文件夹里，不要分开拷贝。\n"
        "2. 账号数据保存在当前浏览器中，换电脑或清理缓存后需重新注册。\n"
        "3. 请不要使用「无痕 / 隐私模式」，否则刚注册的账号会立即失效。\n"
        "4. 建议使用 Edge 或 Chrome 打开。\n"
    )
    with io.open(os.path.join(OUT, "使用说明.txt"), "w", encoding="utf-8", newline="\r\n") as f:
        f.write(readme)
    print("使用说明.txt")


if __name__ == "__main__":
    main()
