# -*- coding: utf-8 -*-
"""原文件阅读回归：PDF 用浏览器内置阅读器内嵌，PPT 用前端引擎直接打开原始 pptx。"""
import sys, time
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8787/"
ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  [PASS] " + name)
    else:
        fail += 1
        print("  [FAIL] " + name + ("  <- " + extra if extra else ""))


with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    pg = b.new_page(viewport={"width": 1440, "height": 900})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append("console:" + m.text) if m.type == "error" else None)

    pg.goto(BASE, wait_until="networkidle")
    pg.fill("#email", "student@zhian.edu.cn")
    pg.fill("#password", "Zhian2026")
    pg.click("#submitBtn")
    pg.wait_for_selector("#mainView:not([hidden])", timeout=15000)

    print("\n【1】PDF 原版预览")
    pg.evaluate("window.ZAWs.openReader(9, 1)")
    pg.wait_for_selector("#wsView:not([hidden])", timeout=15000)
    pg.wait_for_selector("#rdFrame", timeout=15000)
    src = pg.get_attribute("#rdFrame", "src")
    check("PDF 用 iframe 内嵌原文件", "/api/assets/9/file#page=1" in src, str(src))
    check("默认选中原版预览", "on" in (pg.get_attribute("[data-rd='mode-original']", "class") or ""))
    check("原版模式没有文字切片容器", pg.locator("#rdText").count() == 0)
    pg.screenshot(path="E:/WorkBuddy workshop/zhian/server/preview-docview-pdf.png")
    pg.click("[data-rd='mode-text']")
    pg.wait_for_selector("#rdText", timeout=10000)
    check("可切到文字版", pg.locator("#rdText").count() == 1)
    pg.click("[data-rd='mode-original']")
    pg.wait_for_selector("#rdFrame", timeout=10000)
    check("可切回原版", pg.locator("#rdFrame").count() == 1)

    print("\n【2】PPT 原版预览（打开原始 pptx，不转格式）")
    pg.evaluate("window.ZAWs.openReader(12, 1)")
    pg.wait_for_selector(".pptx-preview-slide-wrapper", timeout=60000)
    n = pg.locator(".pptx-preview-slide-wrapper").count()
    check("渲染出幻灯片", n >= 19, str(n))
    check("没有转成 PDF 的链接", "/preview" not in (pg.inner_html("#wsContent")[:4000] or ""))
    check("保留下载原文件入口", "pptx" in (pg.inner_html("#wsContent") or ""))
    pg.screenshot(path="E:/WorkBuddy workshop/zhian/server/preview-docview-ppt.png")

    print("\n【3】PPT 页码跳转与文字版")
    pg.fill("#rdPage", "5")
    pg.press("#rdPage", "Enter")
    pg.wait_for_timeout(900)
    check("跳到第 5 页", pg.input_value("#rdPage") == "5", pg.input_value("#rdPage"))
    pg.click("[data-rd='mode-text']")
    pg.wait_for_selector("#rdText", timeout=10000)
    check("PPT 也能切文字版提问", pg.locator("#rdText").count() == 1)

    print("\n【4】大文件课件")
    t0 = time.time()
    pg.evaluate("window.ZAWs.openReader(3, 1)")
    pg.wait_for_selector(".pptx-preview-slide-wrapper", timeout=120000)
    n2 = pg.locator(".pptx-preview-slide-wrapper").count()
    secs = time.time() - t0
    check("22MB 课件能打开", n2 >= 27, str(n2))
    check("加载在 20 秒内", secs < 20, "%.1fs" % secs)
    print("      加载耗时 %.1fs，幻灯片 %d 页" % (secs, n2))

    print("\n【5】页面错误")
    real = [e for e in errs if "favicon" not in e.lower()]
    check("无 JS 错误", not real, "; ".join(real[:4]))

    print("\n结果：%d 通过 / %d 失败" % (ok, fail))
    b.close()
    sys.exit(1 if fail else 0)
