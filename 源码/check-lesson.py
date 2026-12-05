# -*- coding: utf-8 -*-
"""教师端备课编辑区（图13）端到端回归。"""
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


with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    pg = b.new_page(viewport={"width": 1500, "height": 940})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append("console:" + m.text) if m.type == "error" else None)

    pg.goto(BASE, wait_until="networkidle")
    pg.click(".seg-item[data-role='teacher']")     # 身份必须切到教师
    pg.wait_for_timeout(400)
    pg.fill("#email", "teacher@zhian.edu.cn"); pg.fill("#password", "Zhian2026")
    pg.click("#submitBtn"); pg.wait_for_selector("#mainView:not([hidden])", timeout=15000)

    print("\n【1】教师说「帮我备一节…」→ 备课计划卡")
    pg.fill("#input", "帮我备一节第3章网络安全基础的防火墙技术课，45分钟")
    pg.click("#sendBtn"); pg.wait_for_timeout(1000)
    check("出现备课计划卡", pg.eval_on_selector_all(".plan", "e=>e.length") == 1)
    card = pg.inner_text(".plan")
    print("      ", card.replace("\n", " | ")[:130])
    check("计划卡包含章节/课时/交付物",
          all(k in card for k in ["章节", "课时", "交付物"]))
    check("按钮是「开始备课」", "开始备课" in pg.inner_text(".plan-go"))

    print("\n【2】展开备课编辑工作区")
    pg.click(".plan-go")
    pg.wait_for_selector("#wsView:not([hidden])", timeout=15000)
    check("副导航显示备课编辑", "备课编辑" in pg.inner_text("#wsTaskName"))
    check("标题是备课与课程思政", "备课与课程思政" in pg.inner_text("#wsTitle"))
    check("有「确认并保存」按钮", pg.query_selector("#lsSave") is not None)

    print("\n【3】等待教学稿生成（约 15~30 秒）")
    end = time.time() + 120
    while time.time() < end:
        if pg.eval_on_selector_all(".ls-sec", "e=>e.length") >= 4:
            break
        pg.wait_for_timeout(1500)
    nsec = pg.eval_on_selector_all(".ls-sec", "e=>e.length")
    check("生成出多节教学稿", nsec >= 5, "节数=%d" % nsec)
    body = pg.inner_text("#wsContent")
    for k in ["教学目标", "重点", "活动设计", "讨论问题", "课后任务", "课程思政"]:
        check("含「%s」" % k, k in body)
    check("思政分「案例事实」与「引导建议」",
          "案例事实" in body and "引导建议" in body)
    check("有教学稿标题", len(pg.inner_text(".ls-title")) > 4, pg.inner_text(".ls-title"))

    print("\n【4】编辑内容 / 阅读预览 切换")
    pg.click("[data-tab='read']"); pg.wait_for_timeout(500)
    check("切到阅读预览", pg.eval_on_selector_all(".ls-doc.read", "e=>e.length") == 1)
    check("预览态不可编辑",
          pg.eval_on_selector_all(".ls-text[contenteditable]", "e=>e.length") == 0)
    pg.click("[data-tab='edit']"); pg.wait_for_timeout(500)
    check("回到编辑态可改", pg.eval_on_selector_all(".ls-text[contenteditable]", "e=>e.length") > 0)

    print("\n【5】侧边提修改意见 → 修改稿待确认")
    pg.fill("#wsInput", "把教学活动压缩到 40 分钟，并加一个小组讨论环节")
    pg.click("#wsSend")
    end = time.time() + 120
    while time.time() < end:
        if pg.eval_on_selector_all(".ws-art", "e=>e.length") >= 1:
            break
        pg.wait_for_timeout(1500)
    arts = pg.eval_on_selector_all(".ws-art", "e=>e.map(x=>x.innerText)")
    joined = " ".join(arts)
    check("出现成果卡", len(arts) >= 1, str(len(arts)))
    check("标注等待教师确认", "等待教师确认" in joined, joined[:100])

    print("\n【6】确认并保存 → 形成版本")
    pg.click("#lsSave")
    end = time.time() + 40
    while time.time() < end:
        if "已保存" in pg.inner_text("#wsContent"):
            break
        pg.wait_for_timeout(800)
    check("显示已保存版本", "已保存" in pg.inner_text("#wsContent"),
          pg.inner_text("#wsContent")[:80])
    check("侧栏出现「本次已保存」", "本次已保存" in pg.inner_text("#wsSideBody"))
    pg.screenshot(path="server/preview-lesson.png")

    print("\n【7】落库校验")
    db = sqlite3.connect("server/zhian.db")
    rows = db.execute("SELECT task_id,version,status,data FROM lesson ORDER BY id DESC LIMIT 1").fetchall()
    db.close()
    check("lesson 表有记录", len(rows) > 0)
    if rows:
        tid, ver, st, data = rows[0]
        L = json.loads(data)
        check("状态为 confirmed", st == "confirmed", st)
        check("版本号 >= 1", ver >= 1, str(ver))
        check("存的是完整结构", len(L.get("sections", [])) >= 5, str(len(L.get("sections", []))))

    print("\n【8】身份隔离：学生说备课不触发")
    pg.click("#wsBack"); pg.wait_for_timeout(500)
    pg.click("#userBtn"); pg.wait_for_timeout(300)
    pg.click("[data-act='logout']"); pg.wait_for_timeout(1000)
    if pg.query_selector("#email"):
        pg.click(".seg-item[data-role='student']")     # 退出后身份会停在上次选择，需切回学生
        pg.wait_for_timeout(300)
        pg.fill("#email", "student@zhian.edu.cn"); pg.fill("#password", "Zhian2026")
        pg.click("#submitBtn"); pg.wait_for_selector("#mainView:not([hidden])", timeout=15000)
        pg.fill("#input", "帮我备课")
        pg.click("#sendBtn"); pg.wait_for_timeout(2500)
        check("学生端不出现备课计划卡",
              pg.eval_on_selector_all(".plan", "e=>e.length") == 0)

    check("无 JS 报错", not errs, str(errs)[:300])
    b.close()

print("\n通过 %d 项，失败 %d 项" % (ok, fail))
sys.exit(0 if fail == 0 else 1)
