# -*- coding: utf-8 -*-
"""教师端作业发布与批阅 + 学生端提交回看（2.3）端到端回归。"""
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


def login(pg, role):
    pg.goto(BASE, wait_until="networkidle")
    pg.click(".seg-item[data-role='%s']" % role)
    pg.wait_for_timeout(350)
    mail = "teacher@zhian.edu.cn" if role == "teacher" else "student@zhian.edu.cn"
    pg.fill("#email", mail); pg.fill("#password", "Zhian2026")
    pg.click("#submitBtn"); pg.wait_for_selector("#mainView:not([hidden])", timeout=15000)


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

    print("\n【1】教师：布置作业 → 计划卡")
    login(pg, "teacher")
    pg.fill("#input", "帮我给2301班布置一份防火墙的作业，三道题")
    pg.click("#sendBtn"); pg.wait_for_timeout(1000)
    check("出现作业计划卡", pg.eval_on_selector_all(".plan", "e=>e.length") == 1)
    card = pg.inner_text(".plan")
    print("      ", card.replace("\n", " | ")[:120])
    check("含班级/时限/提示规则/答案开放",
          all(k in card for k in ["面向班级", "作答时限", "提示规则", "答案开放"]))
    check("按钮是「生成发布摘要」", "生成发布摘要" in pg.inner_text(".plan-go"))

    print("\n【2】发布摘要 → 确认发布")
    pg.click(".plan-go")
    pg.wait_for_selector("#wsView:not([hidden])", timeout=15000)
    pg.wait_for_timeout(2500)
    check("副导航显示作业与批阅", "作业与批阅" in pg.inner_text("#wsTaskName"))
    check("显示发布摘要", pg.eval_on_selector_all(".as-sum", "e=>e.length") == 1)
    check("列出题目", pg.eval_on_selector_all(".as-row", "e=>e.length") >= 3,
          str(pg.eval_on_selector_all(".as-row", "e=>e.length")))
    pg.click("[data-as='publish']"); pg.wait_for_timeout(2500)
    check("进入提交列表", "提交与批阅" in pg.inner_text("#wsContent"))
    check("侧栏出现已发布卡", "本次已发布" in pg.inner_text("#wsSideBody"))
    pg.screenshot(path="server/preview-assign-teacher.png")

    print("\n【3】学生：看到作业并作答")
    logout(pg)
    login(pg, "student")
    pg.fill("#input", "我的作业")
    pg.click("#sendBtn"); pg.wait_for_timeout(2500)
    check("打开我的作业", "我的作业" in pg.inner_text("#wsTaskName"))
    rows = pg.eval_on_selector_all(".as-row.sub", "e=>e.length")
    check("列出已发布作业", rows >= 1, str(rows))
    check("状态为未提交", "未提交" in pg.inner_text("#wsContent"))
    pg.click("[data-do]"); pg.wait_for_timeout(2000)
    check("进入作业作答", "作业作答" in pg.inner_text("#wsTaskName"))
    check("有题目与选项", pg.eval_on_selector_all(".ws-opt", "e=>e.length") >= 4)
    check("答案未开放时不显示正确答案",
          "正确答案" not in pg.inner_text("#wsContent"),
          pg.inner_text("#wsContent")[:80])
    for q in pg.query_selector_all(".ws-q"):
        o = q.query_selector(".ws-opt")
        if o: o.click()
    pg.click("[data-as='submitAssign']"); pg.wait_for_timeout(2500)
    check("提交成功提示", "本次" in pg.inner_text("#wsSideBody") or "已提交" in pg.inner_text("#wsSideBody"),
          pg.inner_text("#wsSideBody")[-80:])

    print("\n【4】教师批阅：看到学生作答与 AI 草稿")
    logout(pg)
    login(pg, "teacher")
    pg.fill("#input", "作业")
    pg.click("#sendBtn"); pg.wait_for_timeout(1500)
    pg.click(".plan-go"); pg.wait_for_selector("#wsView:not([hidden])", timeout=15000)
    pg.wait_for_timeout(2500)
    # 直接进入最近一次已发布作业的批阅（走接口更稳）
    pg.evaluate("""async () => {
      const u = window.ZAHome.currentUser();
      const r = await fetch('/api/assignment/teacher?teacher_id=' + u.id).then(x=>x.json());
      window.__aid = r.items[0].id;
    }""")
    aid = pg.evaluate("window.__aid")
    pg.evaluate("""async (aid) => {
      const w = window.ZAWs;
      // 复用内部状态：先打开作业板再切到已发布态
      await w.openAssignmentBoard({ chapter:'第3章 网络安全基础', count:3, className:'网络空间安全 2301 班' });
    }""", aid)
    pg.wait_for_timeout(2500)
    # 用接口读提交情况，验证数据面
    subs = pg.evaluate("""async (aid) => {
      const r = await fetch('/api/assignment/' + aid + '/submissions').then(x=>x.json());
      return r;
    }""", aid)
    check("有学生提交记录", len(subs.get("students", [])) >= 1, str(len(subs.get("students", []))))
    if subs.get("students"):
        s0 = subs["students"][0]
        check("批阅能看到学生作答", any(i.get("my_answer") for i in s0["items"]))
        check("提交数据带选项内容", all(len(i.get("options") or []) >= 2 for i in s0["items"]))
        check("标准答案对教师始终可见", all(i.get("std_answer") for i in s0["items"]))
        check("AI 草稿存在", any(i.get("ai_draft") for i in s0["items"]))
        check("批阅前反馈未发布", not s0["published"], str(s0["published"]))

    print("\n【5】教师发布反馈 → 学生可见")
    fb = pg.evaluate("""async (aid) => {
      const subs = await fetch('/api/assignment/' + aid + '/submissions').then(x=>x.json());
      const s0 = subs.students[0];
      const items = s0.items.map(i => ({feedback_id: i.feedback_id, comment: '注意概念边界，课后再看一次解析。', correct: i.correct}));
      const r = await fetch('/api/assignment/feedback/publish', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({assignment_id: aid, student_id: s0.student_id, items})
      }).then(x=>x.json());
      return r;
    }""", aid)
    check("发布接口成功", fb.get("ok") is True, str(fb))

    logout(pg)
    login(pg, "student")
    pg.fill("#input", "我的作业")
    pg.click("#sendBtn"); pg.wait_for_timeout(2500)
    check("学生看到反馈已发布", "反馈已发布" in pg.inner_text("#wsContent"),
          pg.inner_text("#wsContent")[:100])
    # 我的作业现在把「未提交」排在前面，这里点开反馈已发布的那一份
    rows = pg.query_selector_all("#wsContent .as-row.sub")
    target = None
    for r in rows:
        if "反馈已发布" in r.query_selector(".as-state").inner_text():
            target = r; break
    (target or rows[0]).query_selector("[data-do]").click(); pg.wait_for_timeout(2000)
    check("看到教师评语", "教师反馈" in pg.inner_text("#wsContent"),
          pg.inner_text("#wsContent")[-120:])
    pg.screenshot(path="server/preview-assign-student.png")

    print("\n【5b】判断题答案归一：答案写「对」→ 选项键 A 不能被判错")
    judge = pg.evaluate("""async () => {
      const item = {id: 999001, qtype:'判断题', stem:'状态检测防火墙维护会话表。',
        options:[{key:'A',text:'对'},{key:'B',text:'错'}], answer:'对',
        analysis:'会话表是状态检测的核心。', difficulty:'易', knowledge:'网络安全'};
      const p = await fetch('/api/assignment/publish', {method:'POST',
        headers:{'Content-Type':'application/json'},
        body: JSON.stringify({title:'__TMP_JUDGE__', items:[item], teacher_id: 2, class_id: 1})}).then(r=>r.json());
      const s = await fetch('/api/assignment/submit', {method:'POST',
        headers:{'Content-Type':'application/json'},
        body: JSON.stringify({assignment_id: p.assignment_id, user_id: 1, answers:{'999001':'A'}})}).then(r=>r.json());
      const d = await fetch('/api/assignment/' + p.assignment_id + '/submissions').then(r=>r.json());
      return {aid: p.assignment_id, right: (s.summary||{}).right, std: d.students[0].items[0].std_key};
    }""")
    check("学生答「对」对应的选项被判为正确", judge.get("right") == 1, str(judge))
    check("标准答案归一为选项键 A", judge.get("std") == "A", str(judge))
    db0 = sqlite3.connect("server/zhian.db")
    db0.execute("DELETE FROM feedback WHERE assignment_id=?", (judge.get("aid"),))
    db0.execute("DELETE FROM attempt WHERE assignment_id=?", (judge.get("aid"),))
    db0.execute("DELETE FROM assignment WHERE id=?", (judge.get("aid"),))
    db0.commit(); db0.close()

    print("\n【6】快照隔离：改题库不影响已发布作业")
    db = sqlite3.connect("server/zhian.db")
    snap_before = db.execute("SELECT snapshot FROM assignment ORDER BY id DESC LIMIT 1").fetchone()[0]
    qid = json.loads(snap_before)[0]["id"]
    db.execute("UPDATE question SET stem='【已改动】原题被修改' WHERE id=?", (qid,))
    db.commit(); db.close()
    snap_after = sqlite3.connect("server/zhian.db").execute(
        "SELECT snapshot FROM assignment ORDER BY id DESC LIMIT 1").fetchone()[0]
    check("作业快照未被题库改动污染", snap_before == snap_after)
    check("快照里仍是原题干", "【已改动】" not in snap_after)
    # 复原：把测试改动的题干从快照还原，保持题库干净
    c2 = sqlite3.connect("server/zhian.db")
    orig = {it["id"]: it["stem"] for it in json.loads(snap_after)}
    c2.execute("UPDATE question SET stem=? WHERE id=?", (orig.get(qid, ""), qid))
    c2.commit()
    restored = c2.execute("SELECT stem FROM question WHERE id=?", (qid,)).fetchone()[0]
    c2.close()
    check("测试改动已复原", "【已改动】" not in (restored or ""), (restored or "")[:40])

    check("无 JS 报错", not errs, str(errs)[:300])
    b.close()

print("\n通过 %d 项，失败 %d 项" % (ok, fail))
sys.exit(0 if fail == 0 else 1)
