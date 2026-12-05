# -*- coding: utf-8 -*-
"""复习巩固（先回忆 → 再反馈 → 补遗漏 → 再应用）端到端回归。"""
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

    def wait_done(t=150):
        end = time.time() + t
        calm = 0
        while time.time() < end:
            n = pg.eval_on_selector_all(".msg-ai.streaming", "e=>e.length")
            if n == 0:
                calm += 1
                if calm >= 3:            # 连续三次都静默才认为流式结束
                    return True
            else:
                calm = 0
            pg.wait_for_timeout(900)
        return False

    def last_ai():
        v = pg.eval_on_selector_all(".msg-ai .bubble", "e=>e.length?e[e.length-1].innerText:''")
        return v if isinstance(v, str) else ('' if not v else str(v))

    pg.goto(BASE, wait_until="networkidle")
    pg.fill("#email", "student@zhian.edu.cn"); pg.fill("#password", "Zhian2026")
    pg.click("#submitBtn"); pg.wait_for_selector("#mainView:not([hidden])", timeout=15000)

    print("\n【1】复习意图 → 复习计划卡")
    pg.fill("#input", "帮我复习一下密码学")
    pg.click("#sendBtn"); pg.wait_for_timeout(1000)
    check("出现复习计划卡", pg.eval_on_selector_all(".plan", "e=>e.length") == 1)
    check("计划卡写了四步方式", "先回忆" in pg.inner_text(".plan"))
    check("按钮是「开始复习」", "开始复习" in pg.inner_text(".plan-go"),
          pg.inner_text(".plan-go"))

    print("\n【2】第一步 · 只提问，不给答案")
    pg.click(".plan-go")
    wait_done(150)
    m1 = pg.eval_on_selector_all(".msg-ai .msg-meta", "e=>e[e.length-1].textContent")
    check("元信息标出第 1 步", "第 1 步" in m1, m1)
    t1 = last_ai()
    print("      ", t1[:110].replace("\n", " "))
    check("有内容", len(t1) > 10)
    check("不一次性倒答案（篇幅克制）", len(t1) < 420, "长度=%d" % len(t1))
    check("确实在提问", ("？" in t1 or "?" in t1))

    print("\n【3】第二步 · 学生回答后给反馈")
    pg.fill("#input", "密码学是研究密码编制和破译的学科，主要保证机密性。")
    pg.click("#sendBtn")
    wait_done(150)
    m2 = pg.eval_on_selector_all(".msg-ai .msg-meta", "e=>e.length?e[e.length-1].textContent:''") or ""
    check("推进到第 2 步", "第 2 步" in m2, m2)
    t2 = last_ai()
    print("      ", t2[:110].replace("\n", " "))
    check("反馈里有内容", len(t2) > 20)

    print("\n【4】第三步 · 补遗漏（应带课程引用）")
    pg.fill("#input", "那密码学除了机密性还管什么？")
    pg.click("#sendBtn")
    wait_done(150)
    m3 = pg.eval_on_selector_all(".msg-ai .msg-meta", "e=>e.length?e[e.length-1].textContent:''") or ""
    check("推进到第 3 步", "第 3 步" in m3, m3)
    t3 = last_ai()
    print("      ", t3[:110].replace("\n", " "))
    ncite = pg.eval_on_selector_all(".cite", "e=>e.length")
    check("补充讲解带引用芯片", ncite > 0, "芯片数=%d" % ncite)

    print("\n【5】第四步 · 换个情境再应用")
    pg.fill("#input", "明白了")
    pg.click("#sendBtn")
    wait_done(150)
    m4 = pg.eval_on_selector_all(".msg-ai .msg-meta", "e=>e.length?e[e.length-1].textContent:''") or ""
    check("推进到第 4 步", "第 4 步" in m4, m4)
    t4 = last_ai()
    print("      ", t4[:110].replace("\n", " "))
    check("第四步给出应用题", len(t4) > 10 and ("？" in t4 or "?" in t4))

    print("\n【6】四步走完自动退出复习模式")
    pg.wait_for_timeout(500)
    pg.fill("#input", "谢谢")
    pg.click("#sendBtn")
    wait_done(150)
    m5 = pg.eval_on_selector_all(".msg-ai .msg-meta", "e=>e.length?e[e.length-1].textContent:''") or ""
    check("回到普通助教身份", "复习巩固" not in m5, m5)
    pg.screenshot(path="server/preview-review.png")

    check("无 JS 报错", not errs, str(errs)[:300])
    b.close()

print("\n通过 %d 项，失败 %d 项" % (ok, fail))
sys.exit(0 if fail == 0 else 1)
