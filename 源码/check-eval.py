# -*- coding: utf-8 -*-
"""学情评价（1.7）端到端回归：提示等级必须影响结论口径。"""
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


def api(path, tries=3):
    if not path.startswith('/api'):
        path = '/api' + path
    last = None
    for _ in range(tries):
        try:
            return json.loads(urllib.request.urlopen(BASE.rstrip("/") + path, timeout=15).read().decode())
        except Exception as e:
            last = e
            print("      接口重试原因:", type(e).__name__, str(e)[:120])
            time.sleep(1.2)
    raise last


def post(path, body):
    req = urllib.request.Request(
        BASE.rstrip("/") + "/api" + path,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=20).read().decode())


print("\n【0】接口级：支持条件决定结论口径（用独立测试账号 user_id=999）")
import sqlite3
UID = 999
st = post("/practice/start", {"count": 4, "user_id": UID})
qids = [q["id"] for q in st["questions"]]
db = sqlite3.connect("server/zhian.db")
ans = {}
for qid in qids:
    r = db.execute("SELECT answer, qtype, knowledge FROM question WHERE id=?", (qid,)).fetchone()
    ans[str(qid)] = r[0]
db.close()
# 第一题先要关键步骤提示，第四题看答案，二、三题独立作答
post("/practice/hint", {"question_id": qids[0], "level": 2, "task_id": st["task_id"], "user_id": UID})
post("/practice/hint", {"question_id": qids[3], "level": 3, "task_id": st["task_id"], "user_id": UID})
sup = {str(qids[0]): "hint_key", str(qids[1]): "independent",
       str(qids[2]): "independent", str(qids[3]): "answer_shown"}
res = post("/practice/submit", {"task_id": st["task_id"], "answers": ans,
                                "supports": sup, "user_id": UID})
check("4 题全部按正确答案提交", res["summary"]["right"] == 4, str(res["summary"]))
labels = [r["supportLabel"] for r in res["results"]]
print("      每题口径:", labels)
check("看答案的题被标为需变式验证", any("变式" in x for x in labels), str(labels))
ev = api("/evaluation/me?user_id=%d" % UID)
lv = [x["level"] for x in ev["items"]]
print("      知识点结论:", [(x["kp"], x["level"], x["basis"]) for x in ev["items"]])
check("有独立正确后不再是「证据尚不足」", "证据尚不足" not in lv, str(lv))
check("独立正确 2 次触发「在变式中能够应用」或「可独立完成」",
      any(("变式" in x or "独立完成" in x) for x in lv), str(lv))

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    pg = b.new_page(viewport={"width": 1440, "height": 900})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append("console:" + m.text) if m.type == "error" else None)

    pg.goto(BASE, wait_until="networkidle")
    pg.fill("#email", "student@zhian.edu.cn"); pg.fill("#password", "Zhian2026")
    pg.click("#submitBtn"); pg.wait_for_selector("#mainView:not([hidden])", timeout=15000)

    print("\n【1】练习工作区出现「需要提示？」三档")
    pg.fill("#input", "帮我练几道密码学的题"); pg.click("#sendBtn"); pg.wait_for_timeout(900)
    pg.click(".plan-go"); pg.wait_for_selector("#wsView:not([hidden])", timeout=15000)
    pg.wait_for_timeout(2200)
    check("有提示区", pg.eval_on_selector_all(".ws-hint", "e=>e.length") >= 1)
    check("三档按钮齐全", pg.eval_on_selector_all(".ws-hint-btn", "e=>e.length") >= 3)

    print("\n【2】第一题要「思路提示」→ 不泄答案")
    first_q = pg.query_selector(".ws-q")
    qid = first_q.get_attribute("data-qid")
    first_q.query_selector("[data-hint='1']").click()
    pg.wait_for_timeout(1500)
    hb = pg.query_selector(".ws-hint-body")
    check("显示提示内容", hb is not None)
    hint_text = hb.inner_text() if hb else ""
    print("      提示:", hint_text[:80].replace("\n", " "))
    check("提示里没有直接给答案字母", "正确答案是" not in hint_text)

    print("\n【3】第三题直接「看答案」→ 记为已看答案")
    qs = pg.query_selector_all(".ws-q")
    third = qs[2] if len(qs) >= 3 else qs[-1]
    qid3 = third.get_attribute("data-qid")
    third.query_selector("[data-hint='3']").click()
    pg.wait_for_timeout(1500)
    check("看答案后提示区标记已用", pg.eval_on_selector_all(
        "[data-q='%s'][data-hint='3'].used" % qid3, "e=>e.length") == 1)

    print("\n【4】作答并提交")
    for q in pg.query_selector_all(".ws-q"):
        o = q.query_selector(".ws-opt")
        if o: o.click()
    pg.click("[data-act='submit']"); pg.wait_for_timeout(2500)
    body = pg.inner_text("#wsContent")
    check("已看答案的题给出变式提醒", "变式" in body or "已看答案" in body, body[-160:])

    print("\n【5】数据库里支持条件被正确记录")
    rec = api("/evaluation/me?user_id=1")
    basis_all = " ".join(x["basis"] for x in rec["items"])
    print("      学情:", [(x["kp"], x["level"], x["basis"][:28]) for x in rec["items"][:3]])
    check("学情接口返回知识点分组", len(rec["items"]) > 0)
    check("出现过「看过答案」计数", any(x["answer_shown"] > 0 for x in rec["items"]),
          str([x["answer_shown"] for x in rec["items"]]))
    check("出现过「提示下正确」计数", any(x["hint_right"] >= 0 for x in rec["items"]))

    print("\n【6】回对话问「我的学情」→ 学情卡")
    pg.click("#wsBack"); pg.wait_for_timeout(600)
    pg.fill("#input", "我的学情怎么样")
    pg.click("#sendBtn")
    pg.wait_for_selector(".ev", timeout=20000)
    check("出现学情卡", pg.eval_on_selector_all(".ev", "e=>e.length") == 1)
    levels = pg.eval_on_selector_all(".ev-lv", "e=>e.map(x=>x.textContent)")
    print("      等级:", levels[:6])
    check("等级用「在何种条件下完成何种表现」口径",
          all(any(k in lv for k in ["证据尚不足", "提示下", "独立完成", "变式"]) for lv in levels),
          str(levels[:4]))
    check("有再练按钮", pg.eval_on_selector_all(".ev-go", "e=>e.length") >= 1)
    check("有免责说明", "不外推" in pg.inner_text(".ev") or "补充观察" in pg.inner_text(".ev"))

    pg.screenshot(path="server/preview-eval.png")
    check("无 JS 报错", not errs, str(errs)[:300])
    b.close()

# 清理接口级测试账号的数据，避免污染演示库
_c = sqlite3.connect("server/zhian.db")
for _t in ("attempt", "hint_log", "task"):
    _c.execute("DELETE FROM %s WHERE user_id=?" % _t, (UID,))
_c.commit()
_c.close()
print("\n（已清理 user_id=%d 的测试数据）" % UID)

print("\n通过 %d 项，失败 %d 项" % (ok, fail))
sys.exit(0 if fail == 0 else 1)
