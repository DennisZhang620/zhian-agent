# -*- coding: utf-8 -*-
"""验证浏览器返回键在站内逐级回退，而不跳出站点。"""
import sys, time
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8787/"
EMAIL, PWD = "student@zhian.edu.cn", "Zhian2026"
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
    pg = b.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))

    pg.goto(BASE, wait_until="networkidle")
    pg.fill("#email", EMAIL)
    pg.fill("#password", PWD)
    pg.click("#submitBtn")
    pg.wait_for_selector("#mainView:not([hidden])", timeout=15000)

    def wait_stream_done(t=70):
        end = time.time() + t
        while time.time() < end:
            if pg.eval_on_selector_all(".msg-ai.streaming", "els=>els.length") == 0:
                return True
            pg.wait_for_timeout(500)
        return False

    print("\n【1】进入对话态")
    pg.fill("#input", "什么是零信任")
    pg.click("#sendBtn")
    pg.wait_for_timeout(1200)
    check("进入对话视图", pg.eval_on_selector("#mainView", "e=>e.classList.contains('is-chat')"))
    check("顶栏返回箭头出现", pg.eval_on_selector("#backBtn", "e=>!e.hidden"))
    check("流式回复结束", wait_stream_done())

    print("\n【2】对话态 → 打开历史抽屉")
    pg.click("#historyBtn")
    pg.wait_for_timeout(400)
    check("抽屉已展开", pg.eval_on_selector("#historyDrawer", "e=>e.classList.contains('is-open')"))

    print("\n【3】按浏览器返回：应只关闭抽屉")
    pg.go_back()
    pg.wait_for_timeout(600)
    check("抽屉已关闭", not pg.eval_on_selector("#historyDrawer", "e=>e.classList.contains('is-open')"))
    check("仍在对话态", pg.eval_on_selector("#mainView", "e=>e.classList.contains('is-chat')"))
    check("未离开站点", "127.0.0.1:8787" in pg.url, pg.url)

    print("\n【4】再按浏览器返回：应回到首页问候态")
    pg.go_back()
    pg.wait_for_timeout(600)
    check("已退出对话态", not pg.eval_on_selector("#mainView", "e=>e.classList.contains('is-chat')"))
    check("首页问候语可见", pg.eval_on_selector("#hero", "e=>getComputedStyle(e).display!=='none'"))
    check("顶栏返回箭头已隐藏", pg.eval_on_selector("#backBtn", "e=>e.hidden"))
    check("仍未离开站点", "127.0.0.1:8787" in pg.url, pg.url)
    check("页面未重载（登录态还在）", pg.eval_on_selector("#mainView", "e=>!e.hidden"))

    print("\n【5】会话保留：历史抽屉里能找到刚才的对话")
    pg.click("#historyBtn")
    pg.wait_for_timeout(600)
    titles = pg.eval_on_selector_all(".hitem-title", "els=>els.map(e=>e.textContent.trim())")
    check("历史里存在「什么是零信任」", any("零信任" in t for t in titles), str(titles)[:150])
    pg.click("[data-close-drawer]")
    pg.wait_for_timeout(300)

    print("\n【6】页内返回箭头按钮同样生效")
    pg.fill("#input", "再问一句")
    pg.click("#sendBtn")
    pg.wait_for_timeout(1000)
    check("重新进入对话态", pg.eval_on_selector("#mainView", "e=>e.classList.contains('is-chat')"))
    check("已有内容被补渲染出来", pg.eval_on_selector_all(".msg", "els=>els.length") >= 4,
          "消息数=" + str(pg.eval_on_selector_all(".msg", "els=>els.length")))
    wait_stream_done()
    pg.click("#backBtn")
    pg.wait_for_timeout(700)
    check("点箭头回到首页", not pg.eval_on_selector("#mainView", "e=>e.classList.contains('is-chat')"))

    print("\n【7】注册页返回按钮")
    pg.goto(BASE + "register.html", wait_until="networkidle")
    pg.click("#backBtn")
    pg.wait_for_timeout(900)
    check("注册页返回后到 home.html", "home.html" in pg.url or pg.url.rstrip("/") == BASE.rstrip("/"), pg.url)

    print("\n【8】JS 报错")
    check("无 JS 报错", not errs, str(errs)[:200])

    b.close()

print("\n通过 %d 项，失败 %d 项" % (ok, fail))
sys.exit(0 if fail == 0 else 1)
