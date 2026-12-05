# -*- coding: utf-8 -*-
"""教师端命题编审（图14）端到端回归。"""
import sys, time, json, sqlite3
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


def verify_all(pg):
    """逐题点「核对无误」——AI 生成题必须教师核对答案后才能入库。"""
    n = pg.eval_on_selector_all(".qb-card", "e=>e.length")
    for i in range(n):
        row = pg.query_selector(".qb-card[data-i='%d'] .qb-check" % i)
        if row and "ok" not in (row.get_attribute("class") or ""):
            pg.click(".qb-card[data-i='%d'] [data-ok]" % i)
            pg.wait_for_timeout(150)


before = sqlite3.connect("server/zhian.db").execute(
    "SELECT COUNT(*) FROM question WHERE source_type='generated'").fetchone()[0]

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    pg = b.new_page(viewport={"width": 1500, "height": 940})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append("console:" + m.text) if m.type == "error" else None)

    pg.goto(BASE, wait_until="networkidle")
    pg.click(".seg-item[data-role='teacher']"); pg.wait_for_timeout(400)
    pg.fill("#email", "teacher@zhian.edu.cn"); pg.fill("#password", "Zhian2026")
    pg.click("#submitBtn"); pg.wait_for_selector("#mainView:not([hidden])", timeout=15000)

    print("\n【1】说「出三道防火墙的单选题」→ 命题计划卡")
    pg.fill("#input", "帮我出三道第3章网络安全基础的防火墙单选题")
    pg.click("#sendBtn"); pg.wait_for_timeout(1000)
    check("出现命题计划卡", pg.eval_on_selector_all(".plan", "e=>e.length") == 1)
    card = pg.inner_text(".plan")
    print("      ", card.replace("\n", " | ")[:120])
    check("含章节/知识点/题型/数量",
          all(k in card for k in ["章节", "知识点", "题型", "数量"]))
    check("按钮是「开始命题」", "开始命题" in pg.inner_text(".plan-go"))

    print("\n【2】展开命题编审工作区")
    pg.click(".plan-go")
    pg.wait_for_selector("#wsView:not([hidden])", timeout=15000)
    check("副导航显示命题编审", "命题编审" in pg.inner_text("#wsTaskName"))
    check("标题是命题与编审", "命题与编审" in pg.inner_text("#wsTitle"))

    end = time.time() + 120
    while time.time() < end:
        if pg.eval_on_selector_all(".qb-card", "e=>e.length") >= 3:
            break
        pg.wait_for_timeout(1500)
    n = pg.eval_on_selector_all(".qb-card", "e=>e.length")
    check("生成出题目卡", n >= 3, "题数=%d" % n)
    check("每题有可编辑题干", pg.eval_on_selector_all(".qb-stem", "e=>e.length") >= 3)
    check("每题有解析", pg.eval_on_selector_all(".qb-ana", "e=>e.length") >= 3)
    check("选项可编辑", pg.eval_on_selector_all(".qb-opt-in", "e=>e.length") >= 9)
    check("每题标出正确答案", pg.eval_on_selector_all(".qb-opt.ans", "e=>e.length") >= 3)
    check("有「确认入库」按钮", pg.query_selector("#qbSave") is not None)
    check("每题都带「AI 生成」标记", pg.eval_on_selector_all(".qb-ai", "e=>e.length") == n,
          str(pg.eval_on_selector_all(".qb-ai", "e=>e.length")))
    check("每题有答案核对条", pg.eval_on_selector_all(".qb-check", "e=>e.length") == n)
    check("未核对时不能入库", pg.eval_on_selector("#qbSave", "e=>e.disabled") is True)
    check("核对进度显示 0/n", ("已核对 0/%d" % n) in pg.inner_text("#qbProg"), pg.inner_text("#qbProg"))
    note = pg.query_selector(".qb-note")
    print("      组级提醒:", note.inner_text() if note else "（无）")

    print("\n【2b】全部核对后才允许入库")
    verify_all(pg)
    check("核对完可入库", pg.eval_on_selector("#qbSave", "e=>e.disabled") is False)
    check("进度显示已全部核对", ("已核对 %d/%d" % (n, n)) in pg.inner_text("#qbProg"),
          pg.inner_text("#qbProg"))

    print("\n【3】改题干 + 换答案 + 删一题")
    stem0 = pg.query_selector_all(".qb-stem")[0]
    stem0.fill("（教师修订）某企业边界防火墙默认拒绝所有入站连接，这体现了哪一项基本假设？")
    pg.wait_for_timeout(300)
    pg.click(".qb-card[data-i='0'] .qb-pick[data-k='B']")
    pg.wait_for_timeout(400)
    picked = pg.eval_on_selector(".qb-card[data-i='0'] .qb-opt.ans .qb-key", "e=>e.textContent")
    check("答案可切换", picked.strip() == "B", picked)
    check("改题干/答案后该题退回待核对",
          pg.eval_on_selector(".qb-card[data-i='0'] .qb-check", "e=>!e.classList.contains('ok')"))
    check("退回待核后又不能入库", pg.eval_on_selector("#qbSave", "e=>e.disabled") is True)
    pg.click(".qb-card[data-i='1'] [data-del]")
    pg.wait_for_timeout(500)
    n2 = pg.eval_on_selector_all(".qb-card", "e=>e.length")
    check("删除生效", n2 == n - 1, "剩 %d 题" % n2)
    check("入库按钮随题数更新", "确认入库（%d 题）" % n2 in pg.inner_text("#qbSave"),
          pg.inner_text("#qbSave"))

    print("\n【4】侧栏补充出题（判断题）")
    pg.fill("#wsInput", "再来两道判断题")
    pg.click("#wsSend")
    end = time.time() + 120
    while time.time() < end:
        if pg.eval_on_selector_all(".qb-card", "e=>e.length") > n2:
            break
        pg.wait_for_timeout(1500)
    n3 = pg.eval_on_selector_all(".qb-card", "e=>e.length")
    check("追加了新题", n3 > n2, "%d -> %d" % (n2, n3))
    types = pg.eval_on_selector_all(".qb-tag", "e=>e.map(x=>x.textContent)")
    check("出现判断题", "判断题" in types, str(set(types)))
    pg.screenshot(path="server/preview-question.png")

    print("\n【5】确认入库 → 版本与审核人落库")
    # 追加的判断题同样是 AI 生成，需要重新核对
    check("追加题默认未核对",
          ("已核对" in pg.inner_text("#qbProg")) and pg.eval_on_selector("#qbSave", "e=>e.disabled") is True,
          pg.inner_text("#qbProg"))
    verify_all(pg)
    check("全部核对后入库按钮恢复", pg.eval_on_selector("#qbSave", "e=>e.disabled") is False)
    pg.click("#qbSave")
    end = time.time() + 40
    while time.time() < end:
        if "已入库" in pg.inner_text("#qbSave"):
            break
        pg.wait_for_timeout(800)
    check("按钮显示已入库", "已入库" in pg.inner_text("#qbSave"), pg.inner_text("#qbSave"))
    check("侧栏出现入库成果卡", "本次已入库" in pg.inner_text("#wsSideBody"))

    db = sqlite3.connect("server/zhian.db")
    after = db.execute("SELECT COUNT(*) FROM question WHERE source_type='generated'").fetchone()[0]
    row = db.execute(
        "SELECT qtype,status,version,reviewer_id,audience,source_type FROM question "
        "WHERE source_type='generated' ORDER BY id DESC LIMIT 1").fetchone()
    db.close()
    check("题库新增了生成题", after == before + n3, "%d -> %d" % (before, after))
    check("状态为 published", row and row[1] == "published", str(row))
    check("记录了版本=1", row and row[2] == 1, str(row))
    check("记录了审核人", row and row[3] == 2, str(row))
    check("来源记为 generated", row and row[5] == "generated", str(row))

    print("\n【6】学生端看不到命题入口")
    pg.click("#wsBack"); pg.wait_for_timeout(500)
    pg.click("#userBtn"); pg.wait_for_timeout(300)
    pg.click("[data-act='logout']"); pg.wait_for_timeout(1000)
    if pg.query_selector("#email"):
        pg.click(".seg-item[data-role='student']"); pg.wait_for_timeout(300)
        pg.fill("#email", "student@zhian.edu.cn"); pg.fill("#password", "Zhian2026")
        pg.click("#submitBtn"); pg.wait_for_selector("#mainView:not([hidden])", timeout=15000)
        pg.fill("#input", "帮我出三道防火墙单选题")
        pg.click("#sendBtn"); pg.wait_for_timeout(2500)
        txt = pg.eval_on_selector_all(".plan", "e=>e.length?e[0].innerText:''")
        check("学生端出的是练习卡不是命题卡", "命题" not in txt, txt[:60])

    check("无 JS 报错", not errs, str(errs)[:300])
    b.close()

print("\n通过 %d 项，失败 %d 项" % (ok, fail))
sys.exit(0 if fail == 0 else 1)
