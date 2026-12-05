# -*- coding: utf-8 -*-
"""教师端 2.4 教学成果复用 · 端到端回归。"""
import sys, time, json, sqlite3, os
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8787/"
DB = os.path.join("server", "zhian.db")
ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  [PASS] " + name)
    else:
        fail += 1
        print("  [FAIL] " + name + ("  <- " + extra if extra else ""))


def db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c


with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    pg = b.new_page(viewport={"width": 1500, "height": 940})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append("console:" + m.text) if m.type == "error" else None)

    pg.goto(BASE, wait_until="networkidle")
    pg.click(".seg-item[data-role='teacher']")
    pg.wait_for_timeout(400)
    pg.fill("#email", "teacher@zhian.edu.cn"); pg.fill("#password", "Zhian2026")
    pg.click("#submitBtn"); pg.wait_for_selector("#mainView:not([hidden])", timeout=15000)

    print("\n【1】教师说「打开成果库」→ 成果库工作区")
    pg.fill("#input", "打开成果库")
    pg.click("#sendBtn")
    pg.wait_for_selector("#wsView:not([hidden])", timeout=15000)
    pg.wait_for_selector(".pf-card", timeout=15000)
    check("副导航显示教学成果库", "教学成果库" in pg.inner_text("#wsTaskName"))
    check("标题是教学成果与复用", "教学成果与复用" in pg.inner_text("#wsTitle"))
    check("有类型筛选标签", pg.eval_on_selector_all("[data-pf-type]", "e=>e.length") == 4)
    check("列出三类成果", pg.eval_on_selector_all(".pf-card", "e=>e.length") >= 3)
    kinds = pg.eval_on_selector_all(".pf-type", "e=>e.map(x=>x.textContent)")
    check("含教学稿 / 题目 / 作业", all(k in kinds for k in ["教学稿", "题目", "作业"]), str(kinds))
    total = pg.inner_text("#pfTotal")
    check("统计数字大于 0", total.isdigit() and int(total) > 0, total)

    print("\n【2】类型筛选与搜索")
    pg.click("[data-pf-type='lesson']")
    pg.wait_for_selector(".pf-card", timeout=10000)
    lk = pg.eval_on_selector_all(".pf-type", "e=>e.map(x=>x.textContent)")
    check("筛选后只剩教学稿", lk and all(k == "教学稿" for k in lk), str(lk))
    pg.click("[data-pf-type='all']")
    pg.wait_for_selector(".pf-card", timeout=10000)
    pg.fill("#pfSearch", "防火墙")
    pg.press("#pfSearch", "Enter")
    pg.wait_for_timeout(900)
    check("搜索有结果", pg.eval_on_selector_all(".pf-card", "e=>e.length") >= 1)
    check("结果标题含防火墙", "防火墙" in pg.inner_text("#wsContent"))

    print("\n【3】查看教学稿全文详情")
    pg.fill("#pfSearch", "")                 # 清掉【2】的搜索词
    pg.press("#pfSearch", "Enter")
    pg.wait_for_timeout(500)
    pg.click("[data-pf-type='lesson']")      # 明确锁定教学稿，不依赖卡片顺序
    pg.wait_for_selector(".pf-card", timeout=10000)
    view = pg.query_selector(".pf-card [data-pf='view']")
    if view:
        view.click()
        pg.wait_for_selector(".pf-detail", timeout=10000)
        check("详情面板展开", pg.query_selector(".pf-detail") is not None)
        check("详情含节标题", pg.eval_on_selector_all(".pf-d-sec h4", "e=>e.length") >= 3)
        check("详情可收起", pg.query_selector("[data-pf='closeDetail']") is not None)
        pg.click("[data-pf='closeDetail']")

    print("\n【4】侧栏输入作为检索指令")
    pg.fill("#wsInput", "密码")
    pg.click("#wsSend")
    pg.wait_for_timeout(900)
    check("侧栏检索已执行", "密码" in pg.inner_text("#wsSideBody"))
    pg.fill("#pfSearch", "")            # 清空关键词，否则后续筛选会一直叠加
    pg.press("#pfSearch", "Enter")
    pg.wait_for_selector(".pf-card", timeout=10000)

    print("\n【5】复用教学稿 → 载入草稿（不重新生成）")
    reuse = pg.query_selector(".pf-card [data-pf='reuse'][data-target='lesson']")
    check("教学稿卡有「复用为新教学稿」", reuse is not None)
    src_key = reuse.get_attribute("data-key") if reuse else ""
    if reuse:
        reuse.click()
        pg.wait_for_selector(".ls-doc", timeout=20000)
        check("切到备课编辑工作区", "备课编辑" in pg.inner_text("#wsTaskName"))
        check("载入的是教学稿正文", pg.eval_on_selector_all(".ls-sec", "e=>e.length") >= 4)
        check("保存按钮可用（草稿待确认）",
              pg.query_selector("#lsSave") is not None and not pg.eval_on_selector("#lsSave", "e=>e.disabled"))
        check("侧栏出现复用草稿卡", "复用草稿" in pg.inner_text("#wsSideBody"))
        lesson_before = db().execute("SELECT COUNT(*) n FROM lesson").fetchone()["n"]

    print("\n【6】确认保存 → 形成新成果并写入复用链")
    pg.click("#lsSave")
    pg.wait_for_timeout(1200)
    check("按钮变为已保存", "已保存" in pg.inner_text("#lsSave"))
    c = db()
    lesson_after = c.execute("SELECT COUNT(*) n FROM lesson").fetchone()["n"]
    links = c.execute("SELECT * FROM reuse WHERE source_type='lesson' ORDER BY id DESC LIMIT 1").fetchone()
    c.close()
    check("新增一份教学稿", lesson_after == lesson_before + 1, "%d->%d" % (lesson_before, lesson_after))
    check("复用链已落库", links is not None)
    if links:
        check("来源正确", "lesson:%d" % links["source_id"] == src_key,
              "%s vs %s" % (links["source_id"], src_key))
        check("目标类型正确", links["target_type"] == "lesson", links["target_type"])

    print("\n【7】回到成果库 → 能看到复用链")
    pg.click("#wsBack"); pg.wait_for_timeout(500)
    pg.fill("#input", "打开成果库")
    pg.click("#sendBtn")
    pg.wait_for_selector(".pf-card", timeout=15000)
    txt = pg.inner_text("#wsContent")
    check("新成果标注「复用自」", "复用自" in txt)
    check("原成果标注「被复用」", "被复用" in txt)
    pg.screenshot(path="server/preview-portfolio.png")

    print("\n【8】复用题目 → 命题草稿")
    pg.click("[data-pf-type='question']")
    pg.wait_for_selector(".pf-card", timeout=10000)
    rq = pg.query_selector(".pf-card [data-pf='reuse'][data-target='question']")
    check("题目卡有「加入命题草稿」", rq is not None)
    if rq:
        rq.click()
        pg.wait_for_selector(".qb-card", timeout=20000)
        check("切到命题编审工作区", "命题编审" in pg.inner_text("#wsTaskName"))
        check("题目草稿已载入", pg.eval_on_selector_all(".qb-card", "e=>e.length") >= 1)
        check("入库按钮可用", not pg.eval_on_selector("#qbSave", "e=>e.disabled"))

    print("\n【9】身份隔离：学生不出现成果库")
    pg.click("#wsBack"); pg.wait_for_timeout(500)
    pg.click("#userBtn"); pg.wait_for_timeout(300)
    pg.click("[data-act='logout']"); pg.wait_for_timeout(900)
    if pg.query_selector("#email"):
        pg.click(".seg-item[data-role='student']")
        pg.wait_for_timeout(300)
        pg.fill("#email", "student@zhian.edu.cn"); pg.fill("#password", "Zhian2026")
        pg.click("#submitBtn"); pg.wait_for_selector("#mainView:not([hidden])", timeout=15000)
        pg.fill("#input", "打开成果库")
        pg.click("#sendBtn"); pg.wait_for_timeout(2200)
        check("学生端不展开成果库",
              pg.eval_on_selector("#wsView", "e=>e.hidden") is True or
              pg.eval_on_selector_all("#wsView:not([hidden]) .pf-card", "e=>e.length") == 0)

    check("无 JS 报错", not errs, str(errs)[:300])
    b.close()

print("\n通过 %d 项，失败 %d 项" % (ok, fail))
sys.exit(0 if fail == 0 else 1)
