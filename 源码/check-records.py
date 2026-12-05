# -*- coding: utf-8 -*-
"""学习记录（1.6）端到端回归：记录必须来自数据库，回答不得推测。"""
import sys, time, json, urllib.request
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


truth = json.loads(urllib.request.urlopen(BASE + "api/records?user_id=1").read().decode())
print("数据库实际：任务 %d，作答 %d，正确 %d，上次复习 %s" % (
    len(truth["tasks"]), truth["attempts"]["total"], truth["attempts"]["right"],
    (truth["lastReview"] or {}).get("title")))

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
            if pg.eval_on_selector_all(".msg-ai.streaming", "e=>e.length") == 0:
                calm += 1
                if calm >= 3:
                    return True
            else:
                calm = 0
            pg.wait_for_timeout(900)
        return False

    def last_ai():
        v = pg.eval_on_selector_all(".msg-ai .bubble", "e=>e.length?e[e.length-1].innerText:''")
        return v if isinstance(v, str) else ""

    pg.goto(BASE, wait_until="networkidle")
    pg.fill("#email", "student@zhian.edu.cn"); pg.fill("#password", "Zhian2026")
    pg.click("#submitBtn"); pg.wait_for_selector("#mainView:not([hidden])", timeout=15000)

    print("\n【1】问「我的学习记录」→ 记录卡")
    pg.fill("#input", "我的学习记录")
    pg.click("#sendBtn")
    pg.wait_for_selector(".rec", timeout=20000)
    check("出现学习记录卡", pg.eval_on_selector_all(".rec", "e=>e.length") == 1)
    stats = pg.eval_on_selector_all(".rec-stat b", "e=>e.map(x=>x.textContent)")
    print("      卡片数字:", stats)
    check("作答总数与数据库一致",
          str(truth["attempts"]["total"]) in stats, str(truth["attempts"]["total"]))
    check("显示「本次正确」而不是「已掌握」", "本次正确" in pg.inner_text(".rec"))
    check("有免责说明", "不等于已掌握" in pg.inner_text(".rec"))
    check("列出最近任务", pg.eval_on_selector_all(".rec-row", "e=>e.length") >= 2)
    wait_done(150)
    t1 = last_ai()
    print("      回答:", t1[:140].replace("\n", " "))
    check("回答有内容", len(t1) > 20)
    check("回答引用了真实记录（复习/练习）", ("复习" in t1 or "练习" in t1), t1[:60])

    print("\n【2】问「上次复习到哪里」")
    pg.fill("#input", "上次复习到哪里了？")
    pg.click("#sendBtn")
    wait_done(150)
    t2 = last_ai()
    print("      回答:", t2[:140].replace("\n", " "))
    check("答出上次复习主题", "密码" in t2, t2[:60])
    check("没有编造未记录的内容", "没有相关记录" in t2 or len(t2) < 400)

    print("\n【3】问未记录的章节 → 应说明无记录而非编造")
    pg.fill("#input", "我实验课做到哪一步了？")
    pg.click("#sendBtn")
    wait_done(150)
    t3 = last_ai()
    print("      回答:", t3[:140].replace("\n", " "))
    check("对无记录的事不编造", ("没有" in t3 or "未" in t3 or "暂无" in t3), t3[:60])

    pg.screenshot(path="server/preview-records.png")
    check("无 JS 报错", not errs, str(errs)[:300])
    b.close()

print("\n通过 %d 项，失败 %d 项" % (ok, fail))
sys.exit(0 if fail == 0 else 1)
