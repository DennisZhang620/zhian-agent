# -*- coding: utf-8 -*-
"""教师注册审核回归：管理员是谁、在哪审、审完能不能登录。

链路：教师注册（pending）→ 登录被拦 → 课程管理员在「教师注册审核」页通过 → 教师可登录
      驳回 → 申请删除、账号不存在；非管理员访问审核接口 → 403
"""
import os
import sys
import sqlite3
import requests
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8000/"
DB = os.path.join("server", "zhian.db")
ok = fail = 0
TEMPS = ["tmp_admin_a@zhian.edu.cn", "tmp_admin_b@zhian.edu.cn"]


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  [PASS] " + name)
    else:
        fail += 1
        print("  [FAIL] " + name + ("  <- " + extra if extra else ""))


def api_get(path, **kw):
    return requests.get(BASE.rstrip("/") + path, timeout=20, **kw)


def api_post(path, body):
    return requests.post(BASE.rstrip("/") + path, json=body, timeout=20)


def login(pg, role, email, pwd="Zhian2026"):
    pg.goto(BASE, wait_until="networkidle")
    pg.click(".seg-item[data-role='%s']" % role)
    pg.wait_for_timeout(320)
    pg.fill("#email", email)
    pg.fill("#password", pwd)
    pg.click("#submitBtn")
    pg.wait_for_timeout(1200)


def cleanup():
    db = sqlite3.connect(DB)
    for em in TEMPS:
        r = db.execute("SELECT id FROM user WHERE email=?", (em,)).fetchone()
        if r:
            for c in db.execute("SELECT id FROM class WHERE teacher_id=?", (r[0],)).fetchall():
                db.execute("DELETE FROM enrollment WHERE class_id=?", (c[0],))
                db.execute("DELETE FROM class WHERE id=?", (c[0],))
            db.execute("DELETE FROM enrollment WHERE user_id=?", (r[0],))
            db.execute("DELETE FROM user WHERE id=?", (r[0],))
    db.commit(); db.close()


cleanup()

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    pg = b.new_page(viewport={"width": 1500, "height": 940})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append("console:" + m.text) if m.type == "error" else None)

    print("\n【1】管理员身份：陈海老师是课程管理员")
    r = api_post("/api/auth/login", {"account": "teacher@zhian.edu.cn",
                                     "password": "Zhian2026", "role": "teacher"}).json()
    check("登录返回 is_admin", r.get("user", {}).get("is_admin") is True, str(r)[:120])
    admin_id = r["user"]["id"]

    print("\n【2】教师注册 → 待审核 → 登录被拦")
    reg = api_post("/api/auth/register", {"name": "审核回归甲", "role": "teacher",
                                          "email": TEMPS[0], "password": "Zhian2026",
                                          "class_name": "网络空间安全 2396 班"}).json()
    check("注册成功且状态 pending", reg.get("ok") and reg["user"]["status"] == "pending",
          str(reg)[:120])
    check("注册提示说明需审核", "审核" in (reg.get("message") or ""), reg.get("message"))
    bad = api_post("/api/auth/login", {"account": TEMPS[0], "password": "Zhian2026", "role": "teacher"})
    check("未审核登录被拒 403", bad.status_code == 403, str(bad.status_code))
    check("提示语是「待课程管理员审核」", "课程管理员审核" in bad.json().get("error", ""),
          bad.json().get("error"))

    print("\n【3】权限：非管理员不能读写审核接口")
    nope = api_get("/api/admin/teachers", params={"admin_id": reg["user"]["id"]})
    check("非管理员查列表 403", nope.status_code == 403, str(nope.status_code))
    nope2 = api_post("/api/admin/teachers/%d/approve" % reg["user"]["id"],
                     {"admin_id": reg["user"]["id"]})
    check("非管理员批准 403", nope2.status_code == 403, str(nope2.status_code))

    print("\n【4】管理员界面：入口 + 列表 + 通过")
    login(pg, "teacher", "teacher@zhian.edu.cn")
    pg.click("#userBtn"); pg.wait_for_timeout(400)
    check("用户菜单出现「教师注册审核」", pg.eval_on_selector("#umAdmin", "e=>!e.hidden"))
    pg.click("#umAdmin"); pg.wait_for_timeout(1500)
    check("进入审核工作区", "教师注册审核" in pg.inner_text("#wsTitle"), pg.inner_text("#wsTitle"))
    txt = pg.inner_text("#wsContent")
    check("待审列表含新申请的教师", "审核回归甲" in txt, txt[:120])
    check("显示申请的任教班级", "网络空间安全 2396 班" in txt)
    check("显示审核人（当前账号）", "当前账号：陈海" in txt, txt[-120:])
    pg.screenshot(path="server/ui-admin-page.png")
    # 可能还有其他真实待审教师（例如用户自己注册的），只点目标那一张卡
    target = pg.locator(".ap-card", has_text="审核回归甲").first
    target.locator("[data-approve]").click()
    pg.wait_for_timeout(1600)
    pending_txt = [c.inner_text() for c in pg.query_selector_all(".ap-card")]
    check("通过后待审列表不再有该申请",
          all("审核回归甲" not in t for t in pending_txt), str(pending_txt))
    active_txt = [r.inner_text() for r in pg.query_selector_all(".as-row.sub")]
    check("已通过区出现该教师",
          any("审核回归甲" in t for t in active_txt), str(active_txt))
    pg.click("#wsBack"); pg.wait_for_timeout(500)

    print("\n【5】通过后教师可以登录")
    good = api_post("/api/auth/login", {"account": TEMPS[0], "password": "Zhian2026",
                                        "role": "teacher"}).json()
    check("审核通过后登录成功", good.get("ok") is True, str(good)[:120])
    check("账号带上了任教班级",
          [c["name"] for c in good["user"].get("classes", [])] == ["网络空间安全 2396 班"],
          str(good["user"].get("classes")))

    print("\n【6】驳回：申请被删除，账号不存在")
    reg2 = api_post("/api/auth/register", {"name": "审核回归乙", "role": "teacher",
                                           "email": TEMPS[1], "password": "Zhian2026",
                                           "class_name": "网络空间安全 2395 班"}).json()
    # 此时仍以管理员身份登录着，直接再打开审核页
    pg.click("#userBtn"); pg.wait_for_timeout(300)
    pg.click("#umAdmin"); pg.wait_for_timeout(1500)
    card2 = pg.locator(".ap-card", has_text="审核回归乙").first
    check("待审列表出现第二个申请", card2.count() > 0)
    card2.locator("[data-reject]").click(); pg.wait_for_timeout(300)
    check("驳回需要二次确认", "再点一次" in card2.locator("[data-reject]").inner_text(),
          card2.locator("[data-reject]").inner_text())
    card2.locator("[data-reject]").click(); pg.wait_for_timeout(1600)
    check("驳回后申请消失", "审核回归乙" not in pg.inner_text("#wsContent"))
    gone = api_post("/api/auth/login", {"account": TEMPS[1], "password": "Zhian2026", "role": "teacher"})
    check("驳回后账号已不存在 404", gone.status_code == 404, str(gone.status_code))
    db = sqlite3.connect(DB)
    cls = db.execute("SELECT COUNT(*) FROM class WHERE name='网络空间安全 2395 班'").fetchone()[0]
    db.close()
    check("驳回时清掉了无学生的班级", cls == 0, str(cls))

    print("\n【7】学生端看不到审核入口")
    pg.click("#wsBack"); pg.wait_for_timeout(400)
    pg.click("#userBtn"); pg.wait_for_timeout(250)
    pg.click("[data-act='logout']"); pg.wait_for_timeout(900)
    login(pg, "student", "student@zhian.edu.cn")
    pg.click("#userBtn"); pg.wait_for_timeout(400)
    check("学生菜单没有审核入口", pg.eval_on_selector("#umAdmin", "e=>e.hidden"))

    check("无 JS 报错", not [e for e in errs if "favicon" not in e], str(errs)[:300])
    b.close()

cleanup()
print("\n通过 %d 项，失败 %d 项" % (ok, fail))
sys.exit(0 if fail == 0 else 1)
