# -*- coding: utf-8 -*-
import sys, time
from playwright.sync_api import sync_playwright
BASE = "http://127.0.0.1:8787/"
ok = fail = 0
def check(n, c, e=""):
    global ok, fail
    if c: ok += 1; print("  [PASS] " + n)
    else: fail += 1; print("  [FAIL] " + n + ("  <- " + e if e else ""))

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    pg = b.new_page(viewport={"width": 1440, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append("console:" + m.text) if m.type == "error" else None)

    pg.goto(BASE, wait_until="networkidle")
    pg.fill("#email", "student@zhian.edu.cn"); pg.fill("#password", "Zhian2026")
    pg.click("#submitBtn"); pg.wait_for_selector("#mainView:not([hidden])", timeout=15000)

    print("\n【1】交流中触发计划卡")
    pg.fill("#input", "帮我练几道防火墙的题")
    pg.click("#sendBtn"); pg.wait_for_timeout(900)
    check("出现计划卡", pg.eval_on_selector_all(".plan", "e=>e.length") == 1)
    check("计划卡有目标/范围/题量", pg.eval_on_selector_all(".plan-row", "e=>e.length") == 3,
          str(pg.eval_on_selector_all(".plan-row", "e=>e.map(x=>x.textContent)")))
    check("未自动展开工作区", pg.eval_on_selector("#wsView", "e=>e.hidden"))

    print("\n【2】点开始练习 → 展开作答工作区")
    pg.click(".plan-go"); pg.wait_for_selector("#wsView:not([hidden])", timeout=15000)
    pg.wait_for_timeout(2500)
    check("工作区已展开", not pg.eval_on_selector("#wsView", "e=>e.hidden"))
    check("副导航显示作答工作区", "作答工作区" in pg.inner_text("#wsTaskName"))
    check("题目卡渲染", pg.eval_on_selector_all(".ws-q", "e=>e.length") >= 1,
          "题数=" + str(pg.eval_on_selector_all(".ws-q", "e=>e.length")))
    check("选项可点", pg.eval_on_selector_all(".ws-opt", "e=>e.length") >= 4)
    check("右侧助手栏存在", pg.eval_on_selector_all(".ws-side", "e=>e.length") == 1)
    nq = pg.eval_on_selector_all(".ws-opt", "e=>e.length")
    print("      选项数 =", nq)

    print("\n【3】答题并提交")
    for i in range(3):
        opts = pg.query_selector_all(".ws-q")
        if i < len(opts):
            first = opts[i].query_selector(".ws-opt")
            if first: first.click()
    pg.click("[data-act='submit']")
    pg.wait_for_timeout(2500)
    check("出现反馈卡", pg.eval_on_selector_all(".ws-fb", "e=>e.length") == 1)
    check("显示得分", "题正确" in pg.inner_text(".ws-fb"), pg.inner_text(".ws-fb")[:60])
    check("显示正确答案", "正确答案" in pg.inner_text("#wsContent"))
    print("      反馈：", pg.inner_text(".ws-fb")[:80].replace("\n", " "))

    print("\n【4】收起 / 悬浮球 / 固定")
    pg.click("#wsCollapse"); pg.wait_for_timeout(400)
    check("助手已收起", pg.eval_on_selector("#wsView", "e=>e.classList.contains('side-off')"))
    check("悬浮球出现", not pg.eval_on_selector("#wsBall", "e=>e.hidden"))
    pg.click("#wsBall"); pg.wait_for_timeout(400)
    check("点球重新展开", not pg.eval_on_selector("#wsView", "e=>e.classList.contains('side-off')"))
    pg.click("#wsPin"); pg.wait_for_timeout(300)
    check("固定态可切换", pg.eval_on_selector("#wsPin", "e=>e.classList.contains('on')"))

    print("\n【5】回到对话 + 浏览器返回键")
    pg.screenshot(path="server/preview-ws-answer.png")
    pg.click("#wsBack"); pg.wait_for_timeout(600)
    check("回到对话", pg.eval_on_selector("#wsView", "e=>e.hidden"))
    check("对话内容还在", pg.eval_on_selector_all(".msg", "e=>e.length") >= 2)

    check("无 JS 报错", not errs, str(errs)[:300])
    b.close()

print("\n通过 %d 项，失败 %d 项" % (ok, fail))
sys.exit(0 if fail == 0 else 1)
