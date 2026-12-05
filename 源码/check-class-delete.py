# -*- coding: utf-8 -*-
"""班级归属 + 批量删除回归。

覆盖用户提的两件事：
  ① 学生注册/登录后选班（老师姓名 → 班级），老师注册时班级归到自己名下
  ② 聊天记录、资料库、我的提问的删除能力（含多选/全选）
"""
import os
import sys
import json
import sqlite3
import requests
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8787/"
DB = os.path.join("server", "zhian.db")
ok = fail = 0
TMP_FILES = []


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


def post(path, body):
    return requests.post(BASE.rstrip("/") + path, json=body, timeout=20).json()


def login(pg, role, email=None):
    pg.goto(BASE, wait_until="networkidle")
    pg.click(".seg-item[data-role='%s']" % role)
    pg.wait_for_timeout(350)
    mail = email or ("teacher@zhian.edu.cn" if role == "teacher" else "student@zhian.edu.cn")
    pg.fill("#email", mail)
    pg.fill("#password", "Zhian2026")
    pg.click("#submitBtn")
    pg.wait_for_selector("#mainView:not([hidden])", timeout=15000)
    pg.wait_for_timeout(900)


def logout(pg):
    if pg.query_selector("#wsView") and not pg.eval_on_selector("#wsView", "e=>e.hidden"):
        pg.click("#wsBack"); pg.wait_for_timeout(400)
    pg.click("#userBtn"); pg.wait_for_timeout(250)
    pg.click("[data-act='logout']"); pg.wait_for_timeout(800)


def cleanup(*emails, drop_class=None):
    db = sqlite3.connect(DB)
    if drop_class:
        row = db.execute("SELECT id FROM class WHERE name=?", (drop_class,)).fetchone()
        if row:
            db.execute("DELETE FROM enrollment WHERE class_id=?", (row[0],))
            db.execute("DELETE FROM assignment WHERE class_id=?", (row[0],))
            db.execute("DELETE FROM class WHERE id=?", (row[0],))
    for em in emails:
        row = db.execute("SELECT id FROM user WHERE email=?", (em,)).fetchone()
        if row:
            db.execute("DELETE FROM enrollment WHERE user_id=?", (row[0],))
            db.execute("DELETE FROM ask_teacher WHERE user_id=?", (row[0],))
            db.execute("DELETE FROM user WHERE id=?", (row[0],))
    db.execute("DELETE FROM enrollment WHERE class_id NOT IN (SELECT id FROM class)")
    db.commit(); db.close()


with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    pg = b.new_page(viewport={"width": 1500, "height": 940})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append("console:" + m.text) if m.type == "error" else None)

    print("\n【1】老师姓名 → 班级检索")
    res = api("/api/class/search?teacher=" + requests.utils.quote("陈"))
    names = [c["name"] for c in res.get("items", [])]
    check("按老师姓名能查到班级", len(names) >= 1, str(names))
    check("返回里带任课老师", all(c.get("teacher_name") for c in res["items"]))
    empty = api("/api/class/search?teacher=" + requests.utils.quote("不存在的老师"))
    check("查不到时给出提示文案", empty["items"] == [] and bool(empty.get("note")), str(empty))

    print("\n【2】学生登录缺班级 → 先选班")
    em = "tmp_class_gate@zhian.edu.cn"
    cleanup(em)
    reg = post("/api/auth/register", {"name": "选班回归", "role": "student",
                                      "email": em, "password": "Zhian2026"})
    check("新学生注册成功且未带班级", reg.get("ok") and not reg["user"].get("class"), str(reg)[:80])
    login(pg, "student", em)
    check("登录后弹出选班遮罩", not pg.eval_on_selector("#classGate", "e=>e.hidden"))
    pg.fill("#clTeacher", "陈")
    pg.wait_for_timeout(1200)
    opts = pg.eval_on_selector_all("#clClass option", "e=>e.map(x=>x.textContent)")
    check("填老师姓名后列出班级", len(opts) >= 1 and "老师" in opts[0], str(opts))
    pg.select_option("#clClass", index=0)
    pg.click("#clGo"); pg.wait_for_timeout(1500)
    check("加入后遮罩关闭", pg.eval_on_selector("#classGate", "e=>e.hidden"))
    pg.click("#userBtn"); pg.wait_for_timeout(400)
    cls_label = pg.inner_text("#umClass")
    check("用户菜单显示班级与老师", "班级" in cls_label and "陈海" in cls_label, cls_label)
    pg.click("#userBtn"); pg.wait_for_timeout(200)
    joined = api("/api/class/mine?user_id=%d" % reg["user"]["id"])
    check("后端已记录班级归属", bool(joined.get("class")), str(joined)[:100])

    print("\n【3】老会话（本地没存班级）不再重复拦截")
    pg.evaluate("""() => {
      const s = JSON.parse(localStorage.getItem('zhian.session.v1'));
      delete s.klass; delete s.classes;
      localStorage.setItem('zhian.session.v1', JSON.stringify(s));
    }""")
    pg.reload(wait_until="networkidle"); pg.wait_for_timeout(1600)
    check("已有班级的老会话不被再拦", pg.eval_on_selector("#classGate", "e=>e.hidden"))
    pg.click("#userBtn"); pg.wait_for_timeout(400)
    check("从服务端补齐了班级标签", "班级" in pg.inner_text("#umClass"), pg.inner_text("#umClass"))
    pg.click("#userBtn"); pg.wait_for_timeout(200)
    logout(pg)

    print("\n【4】老师注册：班级自动归属自己的账号")
    tem = "tmp_class_teacher@zhian.edu.cn"
    cleanup(tem, drop_class="网络空间安全 2399 班")
    treg = post("/api/auth/register", {"name": "回归老师", "role": "teacher", "email": tem,
                                       "password": "Zhian2026", "class_name": "网络空间安全 2399 班"})
    check("老师注册成功", treg.get("ok") is True, str(treg)[:100])
    check("名下班里有刚填的班级", any(c["name"] == "网络空间安全 2399 班"
                                    for c in treg["user"].get("classes", [])), str(treg)[:120])
    found = api("/api/class/search?teacher=" + requests.utils.quote("回归老师"))
    check("学生能按该老师姓名查到班级",
          [c["name"] for c in found["items"]] == ["网络空间安全 2399 班"], str(found)[:120])
    dup = post("/api/auth/register", {"name": "另一个老师", "role": "teacher",
                                      "email": "tmp_dup_teacher@zhian.edu.cn",
                                      "password": "Zhian2026", "class_name": "网络空间安全 2399 班"})
    check("同名班级不能被第二个老师抢走", dup.get("ok") is False, str(dup)[:100])
    cleanup("tmp_dup_teacher@zhian.edu.cn")

    print("\n【5】聊天记录：多选 / 全选 / 删除")
    login(pg, "student")
    pg.evaluate("""() => {
      const now = Date.now();
      const mk = (id, title) => ({ id: id, title: title, created: now, updated: now,
        messages: [{role:'user',content:'提问',ts:now},{role:'assistant',content:'回答',ts:now}] });
      localStorage.setItem('zhian.chats.v1', JSON.stringify({
        'student@zhian.edu.cn': [mk('tmp_c1','批量删除测试一'), mk('tmp_c2','批量删除测试二')]
      }));
    }""")
    pg.reload(wait_until="networkidle"); pg.wait_for_timeout(1200)
    pg.click("#historyBtn"); pg.wait_for_timeout(800)
    check("列出两条真实记录", pg.eval_on_selector_all("#drList .hitem[data-cid]", "e=>e.length") == 2)
    pg.click("#drEdit"); pg.wait_for_timeout(400)
    check("进入管理模式后出现勾选框", pg.eval_on_selector_all("#drList .hcheck", "e=>e.length") >= 2)
    check("批量操作条可见", not pg.eval_on_selector("#drBulk", "e=>e.hidden"))
    pg.click("#drAll"); pg.wait_for_timeout(400)
    check("全选把真实记录都选中", "已选 2 条" in pg.inner_text("#drSelInfo"), pg.inner_text("#drSelInfo"))
    pg.click("#drDel"); pg.wait_for_timeout(300)
    check("删除需要二次确认", "再点一次" in pg.inner_text("#drDel"), pg.inner_text("#drDel"))
    pg.click("#drDel"); pg.wait_for_timeout(600)
    check("删除后列表清空", pg.eval_on_selector_all("#drList .hitem[data-cid]", "e=>e.length") == 0)
    left = pg.evaluate("() => JSON.parse(localStorage.getItem('zhian.chats.v1') || '{}')['student@zhian.edu.cn'] || []")
    check("本地会话存储同步清空", len(left) == 0, str(left)[:80])
    pg.screenshot(path="server/preview-history-bulk.png")
    pg.click("#drEdit"); pg.wait_for_timeout(300)
    pg.click("[data-close-drawer]"); pg.wait_for_timeout(400)

    print("\n【6】资料库：上传两份 → 全选删除")
    logout(pg)
    login(pg, "teacher")
    for i in (1, 2):
        f = os.path.abspath("_tmp_class_del_%d.md" % i)
        with open(f, "w", encoding="utf-8") as fh:
            fh.write("# 批量删除回归 %d\n\n内容 %d\n" % (i, i))
        TMP_FILES.append(f)
    pg.click("#assetsBtn"); pg.wait_for_timeout(700)
    for f in TMP_FILES:
        with pg.expect_file_chooser() as fc:
            pg.click("#asUpload")
        fc.value.set_files(f)
        pg.wait_for_timeout(4500)
    pg.click("[data-close-assets]"); pg.wait_for_timeout(300)
    pg.click("#assetsBtn"); pg.wait_for_timeout(400)
    pg.click("#asManage"); pg.wait_for_timeout(1500)
    check("资料库管理已打开", "课程资料与索引" in pg.inner_text("#wsTitle"))
    check("能看到自己上传的两份", pg.eval_on_selector_all(".am-src.mine", "e=>e.length") == 2,
          str(pg.eval_on_selector_all(".am-src.mine", "e=>e.length")))
    pg.click("[data-am2='edit']"); pg.wait_for_timeout(500)
    check("管理模式下预置资料标为不可选",
          pg.eval_on_selector_all(".am-chk.off", "e=>e.length") >= 10)
    check("只有自己的资料有勾选框", pg.eval_on_selector_all(".am-chk input", "e=>e.length") == 2)
    pg.click("[data-am2='all']"); pg.wait_for_timeout(400)
    check("全选自己上传的两份", "已选 2 份" in pg.inner_text(".am-selinfo"), pg.inner_text(".am-selinfo"))
    pg.click("[data-am2='delSel']"); pg.wait_for_timeout(300)
    check("批量删除需要二次确认", "再点一次" in pg.inner_text(".am-delbtn"), pg.inner_text(".am-delbtn"))
    pg.click("[data-am2='delSel']"); pg.wait_for_timeout(3500)
    check("两份都删掉了", pg.eval_on_selector_all(".am-src.mine", "e=>e.length") == 0)
    db = sqlite3.connect(DB)
    left_assets = db.execute("SELECT COUNT(*) FROM asset WHERE title LIKE '_tmp_class_del_%'").fetchone()[0]
    db.close()
    check("数据库里也没有残留", left_assets == 0, str(left_assets))
    pg.screenshot(path="server/preview-assets-bulk.png")
    pg.click("#wsBack"); pg.wait_for_timeout(400)
    logout(pg)

    print("\n【7】我的提问：未回复可撤回")
    login(pg, "student")
    ask = post("/api/ask/create", {"user_id": 1, "question": "这是一条待撤回的测试提问", "context": "回归"})
    check("先造一条待回复提问", ask.get("ok") is True, str(ask)[:80])
    pg.reload(wait_until="networkidle"); pg.wait_for_timeout(1200)
    pg.click("#chips .chip[data-ci='1']"); pg.wait_for_timeout(1200)
    check("我的提问里出现撤回按钮", pg.query_selector("[data-ask-del]") is not None)
    pg.click("[data-ask-del]"); pg.wait_for_timeout(300)
    check("撤回需要二次确认", "再点一次" in pg.inner_text("[data-ask-del]"), pg.inner_text("[data-ask-del]"))
    pg.click("[data-ask-del]"); pg.wait_for_timeout(1200)
    mine = api("/api/ask/mine?user_id=1")["items"]
    check("撤回后列表里没有了", all("待撤回的测试提问" not in x["question"] for x in mine), str(len(mine)))

    check("无 JS 报错", not [e for e in errs if "favicon" not in e], str(errs)[:300])
    b.close()

cleanup("tmp_class_gate@zhian.edu.cn", "tmp_class_teacher@zhian.edu.cn",
        drop_class="网络空间安全 2399 班")
for f in TMP_FILES:
    if os.path.exists(f):
        os.remove(f)
db = sqlite3.connect(DB)
db.execute("DELETE FROM enrollment WHERE class_id IN (SELECT id FROM class WHERE name='网络空间安全 2399 班')")
db.execute("DELETE FROM class WHERE name='网络空间安全 2399 班'")
db.commit(); db.close()

print("\n通过 %d 项，失败 %d 项" % (ok, fail))
sys.exit(0 if fail == 0 else 1)
