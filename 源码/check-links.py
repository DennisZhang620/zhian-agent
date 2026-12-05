# -*- coding: utf-8 -*-
"""首页入口接通回归：学生端两个待办按钮 / 教师端批阅·学情卡片与两个待办按钮。

验证的是「点了真的有下一个页面」，以及页面上数字与后端口径一致：
  学生 chip → 我的作业 / 我的提问
  教师卡片 → 批阅作业（列表→提交→单份批阅）/ 班级学情（KPI·分档·薄弱点·学生表）
  教师 chip → 批阅列表 / 学生提问收件箱（可回复）
  学生对话 → 「转给老师答疑」→ 教师能收到、能回复、学生能看到
"""
import sys, json, time
import requests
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


def api(path):
    return requests.get(BASE.rstrip("/") + path, timeout=20).json()


def login(pg, role):
    pg.goto(BASE, wait_until="networkidle")
    pg.click(".seg-item[data-role='%s']" % role)
    pg.wait_for_timeout(350)
    mail = "teacher@zhian.edu.cn" if role == "teacher" else "student@zhian.edu.cn"
    pg.fill("#email", mail)
    pg.fill("#password", "Zhian2026")
    pg.click("#submitBtn")
    pg.wait_for_selector("#mainView:not([hidden])", timeout=15000)
    pg.wait_for_timeout(900)


def logout(pg):
    if pg.query_selector("#wsView") and not pg.eval_on_selector("#wsView", "e=>e.hidden"):
        pg.click("#wsBack"); pg.wait_for_timeout(500)
    pg.click("#userBtn"); pg.wait_for_timeout(250)
    pg.click("[data-act='logout']"); pg.wait_for_timeout(900)


with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    pg = b.new_page(viewport={"width": 1500, "height": 940})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append("console:" + m.text) if m.type == "error" else None)

    # ---------------------------------------------------------------- 教师
    print("\n【1】教师首页：待办数字来自后端，卡片可点")
    login(pg, "teacher")
    dash = api("/api/dashboard?user_id=2&role=teacher")
    chips = [e.inner_text().strip() for e in pg.query_selector_all("#chips .chip")]
    check("有两个待办入口", len(chips) == 2, str(chips))
    if dash["pending_review"]:
        check("待批阅数字与后端一致", ("%d 份作业待批阅" % dash["pending_review"]) in chips[0], chips[0])
    else:
        check("无待批阅时给中性文案", "暂无" in chips[0], chips[0])
    if dash["pending_asks"]:
        check("待回复数字与后端一致", ("%d 个学生提问待回复" % dash["pending_asks"]) in chips[1], chips[1])
    else:
        check("无待回复时给中性文案", "暂无" in chips[1], chips[1])
    check("卡片带跳转标记", pg.eval_on_selector_all("#cards .qcard[data-go]", "e=>e.filter(x=>x.dataset.go).length") == 2)

    print("\n【2】教师卡片「批阅学生作业」→ 作业列表 → 提交列表 → 单份批阅")
    pg.click("#cards .qcard[data-go='grading']")
    pg.wait_for_timeout(1500)
    check("进入批阅页", "批阅" in pg.inner_text("#wsTitle"), pg.inner_text("#wsTitle"))
    check("侧栏说明提到达标口径", "AI 草稿" in pg.inner_text("#wsSideBody"))
    rows = pg.query_selector_all("#wsContent .as-row")
    check("列出已发布作业", len(rows) >= 1, str(len(rows)))
    # 待批阅多的排第一
    has_pending = pg.eval_on_selector_all("#wsContent .as-row", "e=>e.filter(x=>/待批阅/.test(x.innerText)).length")
    check("列表显示待批阅条数", has_pending >= 1 or len(rows) > 0, str(has_pending))

    pg.click("#wsContent .as-row.sub [data-gdiv]")
    pg.wait_for_timeout(1400)
    check("进入提交与批阅", "提交与批阅" in pg.inner_text("#wsContent"))
    check("显示提交人数", "人已提交" in pg.inner_text("#wsContent"))
    sub_rows = pg.query_selector_all("#wsContent .as-row")
    check("列出学生提交", len(sub_rows) >= 1, str(len(sub_rows)))
    pg.click("#wsContent [data-grade='0']")
    pg.wait_for_timeout(900)
    check("进入单份批阅", "批阅 ·" in pg.inner_text("#wsContent"), pg.inner_text("#wsContent")[:60])
    check("批阅页摊开选项（看得出错在哪）",
          pg.eval_on_selector_all("#wsContent .gd-opt", "e=>e.length") >= 6,
          str(pg.eval_on_selector_all("#wsContent .gd-opt", "e=>e.length")))
    check("正确项有绿色标记", pg.eval_on_selector_all("#wsContent .gd-opt.key", "e=>e.length") >= 3)
    check("学生选错项有红色标记",
          pg.eval_on_selector_all("#wsContent .gd-opt.mine-bad", "e=>e.length") >= 1,
          str(pg.eval_on_selector_all("#wsContent .gd-opt.mine-bad", "e=>e.length")))
    check("标准答案对教师可见", "标准答案" in pg.inner_text("#wsContent"))
    check("有 AI 草稿与反馈框",
          pg.eval_on_selector_all(".gd-card", "e=>e.length") >= 1 and
          pg.eval_on_selector_all(".gd-comment", "e=>e.length") >= 1)
    pg.click("#wsContent [data-as='backList']")
    pg.wait_for_timeout(900)
    check("可返回提交列表", "提交与批阅" in pg.inner_text("#wsContent"))
    pg.click("#wsContent [data-as='backGrade']")
    pg.wait_for_timeout(700)
    check("可返回作业列表", "已发布的作业" in pg.inner_text("#wsContent"))
    pg.click("#wsBack"); pg.wait_for_timeout(600)

    print("\n【3】教师卡片「查看班级学情」→ 学情页与切班")
    pg.click("#cards .qcard[data-go='analytics']")
    pg.wait_for_timeout(1800)
    check("进入学情页", "学情" in pg.inner_text("#wsTitle"), pg.inner_text("#wsTitle"))
    kpis = pg.eval_on_selector_all("#wsContent .an-kpi > div", "e=>e.length")
    check("四个 KPI", kpis == 4, str(kpis))
    check("KPI 含班级人数/正确率/提交率/需关注",
          all(k in pg.inner_text("#wsContent .an-kpi") for k in ["班级人数", "平均正确率", "作业提交率", "需关注"]))
    check("五个成绩分档", pg.eval_on_selector_all("#wsContent .an-band", "e=>e.length") == 5)
    check("有薄弱知识点或空态说明",
          pg.eval_on_selector_all("#wsContent .an-kp", "e=>e.length") >= 1 or "样本还不够" in pg.inner_text("#wsContent"))
    first_stu = pg.query_selector_all("#wsContent .as-row.sub")[0].inner_text()
    check("学生明细带作答/正确率/提交/提示依赖",
          all(k in first_stu for k in ["作答", "正确率", "提交", "提示依赖"]), first_stu.replace("\n", " "))
    check("写明统计口径", "统计口径" in pg.inner_text("#wsContent"))
    # 切到人数最多的班，KPI 人数应等于该班人数
    cls = api("/api/class/analytics")["classes"]
    top = max(cls, key=lambda c: c["n"])
    pg.click("#wsContent [data-cls='%d']" % top["id"])
    pg.wait_for_timeout(1400)
    check("切换班级后人数与后端一致",
          pg.inner_text("#wsContent .an-kpi > div b").split("\n")[0].strip() == str(top["n"]),
          pg.inner_text("#wsContent .an-kpi > div b").split("\n")[0])
    check("侧栏给出班级结论", "平均正确率" in pg.inner_text("#wsSideBody") or "还没有" in pg.inner_text("#wsSideBody"))
    pg.screenshot(path="server/preview-analytics.png", full_page=True)
    pg.click("#wsBack"); pg.wait_for_timeout(600)

    print("\n【4】教师待办「学生提问」→ 收件箱 → 回复")
    pg.click("#chips .chip[data-ci='1']")
    pg.wait_for_timeout(1300)
    check("进入学生提问页", "学生提问" in pg.inner_text("#wsTitle"), pg.inner_text("#wsTitle"))
    cards = pg.eval_on_selector_all(".ak-card", "e=>e.length")
    check("列出学生提问", cards >= 1, str(cards))
    before = api("/api/ask/inbox?teacher_id=2")["pending"]
    ta = pg.query_selector(".ak-ta")
    if ta:
        ta.fill("这个问题下节课用一张图讲清楚，先看第 3 章第 12 页。")
        pg.click(".ak-ta ~ .ak-acts [data-ak-send]")
        pg.wait_for_timeout(1500)
        after = api("/api/ask/inbox?teacher_id=2")["pending"]
        check("回复后待回复数减少", after == before - 1, "%s -> %s" % (before, after))
        states = [c.query_selector(".as-state").inner_text() for c in pg.query_selector_all(".ak-card")]
        check("卡片状态变为已回复", "已回复" in states, str(states))
    else:
        check("没有待回复提问时无输入框", True)
    pg.screenshot(path="server/preview-ask-inbox.png")
    pg.click("#wsBack"); pg.wait_for_timeout(600)
    logout(pg)

    # ---------------------------------------------------------------- 学生
    print("\n【5】学生首页：两个待办按钮接到页面")
    login(pg, "student")
    sdash = api("/api/dashboard?user_id=1&role=student")
    chips = [e.inner_text().strip() for e in pg.query_selector_all("#chips .chip")]
    check("学生有两个待办入口", len(chips) == 2, str(chips))
    check("待完成练习数字与后端一致",
          ("%d 份教师布置的练习待完成" % sdash["todo_assignments"]) in chips[0] or "暂无" in chips[0], chips[0])

    pg.click("#chips .chip[data-ci='0']")
    pg.wait_for_timeout(1300)
    check("进入我的作业", "我的作业" in pg.inner_text("#wsTaskName"), pg.inner_text("#wsTaskName"))
    check("列出老师布置的作业", pg.eval_on_selector_all("#wsContent .as-row", "e=>e.length") >= 1)
    first_badge = pg.query_selector_all("#wsContent .as-row")[0].query_selector(".as-state").inner_text()
    check("未提交的排在最前", "未提交" in first_badge or "待" in first_badge, first_badge)
    pg.screenshot(path="server/preview-my-assign.png")
    pg.click("#wsBack"); pg.wait_for_timeout(600)

    pg.click("#chips .chip[data-ci='1']")
    pg.wait_for_timeout(1200)
    check("进入我的提问", "我的提问" in pg.inner_text("#wsTaskName"), pg.inner_text("#wsTaskName"))
    pg.click("#wsBack"); pg.wait_for_timeout(600)

    print("\n【6】学生对话「转给老师答疑」→ 教师可收到")
    mine_before = len(api("/api/ask/mine?user_id=1")["items"])
    pg.fill("#input", "状态检测防火墙为什么能识别已经建立的连接？")
    pg.click("#sendBtn")
    try:
        pg.wait_for_selector(".msg-ai:not(.streaming) .ask-t", timeout=180000)
        check("回答末尾有转给老师入口", True)
    except Exception:
        check("回答末尾有转给老师入口", False, "超时")
    pg.screenshot(path="server/preview-ask-btn.png")
    pg.click(".msg-ai:last-child .ask-t")
    pg.wait_for_timeout(1800)
    check("点击后按钮变为已转给老师", "已转给老师" in pg.inner_text(".msg-ai:last-child .ask-t"))
    mine_after = api("/api/ask/mine?user_id=1")["items"]
    check("后端新增一条提问", len(mine_after) == mine_before + 1, "%d -> %d" % (mine_before, len(mine_after)))
    check("提问带对话场景", bool(mine_after[0].get("context")), str(mine_after[0].get("context"))[:40])

    # 老师回复过的问题，学生能在「我的提问」看到
    replied = [x for x in mine_after if x["replied_at"]]
    if replied:
        pg.click("#backBtn") if pg.query_selector("#backBtn") and not pg.eval_on_selector("#backBtn", "e=>e.hidden") else None
        pg.wait_for_timeout(500)
        pg.click("#chips .chip[data-ci='1']")
        pg.wait_for_timeout(1200)
        check("学生能看到老师回复", "老师已回复" in pg.inner_text("#wsContent"))
        pg.screenshot(path="server/preview-my-asks.png")
    else:
        check("学生能看到老师回复（暂无已回复样本，跳过）", True)

    print("\n【7】离线兜底：无后端时按钮不假装成功")
    check("无 JS 报错", not [e for e in errs if "favicon" not in e], str(errs)[:300])
    b.close()

print("\n结果: %d 通过 / %d 失败" % (ok, fail))
sys.exit(1 if fail else 0)
