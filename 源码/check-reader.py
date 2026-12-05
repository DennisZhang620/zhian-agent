# -*- coding: utf-8 -*-
"""阅读工作区 + 引用芯片端到端回归。"""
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
    pg.fill("#email", "student@zhian.edu.cn"); pg.fill("#password", "Zhian2026")
    pg.click("#submitBtn"); pg.wait_for_selector("#mainView:not([hidden])", timeout=15000)

    print("\n【1】从课程资料抽屉进入阅读工作区")
    pg.wait_for_timeout(600)
    pg.click("#assetsBtn"); pg.wait_for_timeout(1200)
    check("抽屉列出资料", pg.eval_on_selector_all(".as-item", "e=>e.length") >= 10,
          str(pg.eval_on_selector_all(".as-item", "e=>e.length")))
    btn = pg.query_selector(".as-act[data-aid='9']")
    check("存在可打开的 PDF", btn is not None)
    if btn:
        btn.click()
        pg.wait_for_selector("#wsView:not([hidden])", timeout=15000)
        pg.wait_for_timeout(1800)

    print("\n【2】阅读工作区结构")
    check("进入阅读工作区", "阅读工作区" in pg.inner_text("#wsTaskName"))
    check("显示资料名", len(pg.inner_text("#wsTitle")) > 2, pg.inner_text("#wsTitle"))
    check("有目录", pg.eval_on_selector_all(".rd-toc-i", "e=>e.length") >= 3,
          str(pg.eval_on_selector_all(".rd-toc-i", "e=>e.length")))
    check("有正文", pg.eval_on_selector_all(".rd-text", "e=>e.length") == 1)
    check("有翻页控件", pg.query_selector("#rdPage") is not None)
    check("有搜索框", pg.query_selector("#rdSearch") is not None)
    check("有查看原页", pg.query_selector("a.rd-btn[href*='/file#page=']") is not None)
    txt0 = pg.inner_text(".rd-text")[:60]
    print("      正文:", txt0.replace("\n", " "))

    print("\n【3】翻页与搜索")
    pg.click("[data-rd='next']"); pg.wait_for_timeout(1200)
    check("翻到下一页", pg.eval_on_selector("#rdPage", "e=>+e.value") == 2,
          pg.eval_on_selector("#rdPage", "e=>e.value"))
    pg.fill("#rdSearch", "状态检测"); pg.press("#rdSearch", "Enter")
    pg.wait_for_timeout(1500)
    p_after = pg.eval_on_selector("#rdPage", "e=>+e.value")
    check("搜索后跳到命中页", p_after > 2, "跳到了第 %d 页" % p_after)

    print("\n【4】选中文字 → 就这段提问")
    pg.eval_on_selector(".rd-text", """e=>{
      const r=document.createRange(); r.selectNodeContents(e); 
      const s=getSelection(); s.removeAllRanges(); s.addRange(r);
      const ev=new MouseEvent('mouseup',{bubbles:true}); e.dispatchEvent(ev);
    }""")
    pg.wait_for_timeout(500)
    check("浮出提问条", not pg.eval_on_selector("#rdSelBar", "e=>e.hidden"))
    pg.click("#rdAskSel"); pg.wait_for_timeout(400)
    val = pg.eval_on_selector("#wsInput", "e=>e.value")
    check("选中内容带进提问框", "这段" in val and len(val) > 20, val[:60])

    print("\n【5】回对话 → 提问 → 引用芯片可点")
    pg.click("#wsBack"); pg.wait_for_timeout(500)
    pg.fill("#input", "状态检测防火墙比包过滤多做了什么？")
    pg.click("#sendBtn")
    # 等流式结束
    end = time.time() + 90
    while time.time() < end:
        pg.wait_for_timeout(1000)
        if pg.eval_on_selector_all(".msg-ai.streaming", "e=>e.length") == 0 and \
           pg.eval_on_selector_all(".cite", "e=>e.length") > 0:
            break
    ncite = pg.eval_on_selector_all(".cite", "e=>e.length")
    check("回答里出现引用芯片", ncite > 0, "芯片数=%d" % ncite)
    if ncite:
        label = pg.eval_on_selector(".cite", "e=>e.textContent")
        print("      引用芯片:", label)
        check("芯片带页码", "P" in label, label)
        pg.click(".cite"); pg.wait_for_selector("#wsView:not([hidden])", timeout=10000)
        pg.wait_for_timeout(1500)
        page_now = pg.eval_on_selector("#rdPage", "e=>+e.value")
        check("点引用打开到对应页", page_now > 1, "第 %d 页" % page_now)
        pg.screenshot(path="server/preview-ws-reader.png")

    check("无 JS 报错", not errs, str(errs)[:300])
    b.close()

print("\n通过 %d 项，失败 %d 项" % (ok, fail))
sys.exit(0 if fail == 0 else 1)
