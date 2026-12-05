# -*- coding: utf-8 -*-
"""教师手动增删资料库 · 端到端回归（上传即建索引 / 重建 / 删除 / 权限隔离）。"""
import sys, os, sqlite3, json
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8787/"
DB = os.path.join("server", "zhian.db")
ASSETS = os.path.join("server", "assets-lib")
TMP = os.path.join("server", "_check_upload.txt")
MARK = "知安自检标记"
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


with open(TMP, "w", encoding="utf-8") as f:
    f.write("课程补充资料 · 自检用\n\n" + MARK +
            "：防火墙状态检测会跟踪连接的状态表，并根据规则决定放行或丢弃。\n\n"
            "本段落用于验证教师上传的资料能被页级切片、倒排索引与引用定位命中。\n")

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

    print("\n【0】顶栏「课程资料」抽屉：教师可见上传入口")
    pg.click("#assetsBtn"); pg.wait_for_timeout(900)
    check("抽屉打开", "is-open" in (pg.get_attribute("#assetsDrawer", "class") or ""))
    check("教师能看到「上传资料」按钮", pg.eval_on_selector("#asUpload", "e=>!e.hidden"))
    check("教师能看到「资料库管理」入口", pg.eval_on_selector("#asManage", "e=>!e.hidden"))
    check("抽屉里列出课程资料", pg.eval_on_selector_all(".as-item", "e=>e.length") >= 10)
    pg.click("[data-close-assets]"); pg.wait_for_timeout(500)

    print("\n【1】教师说「管理资料库」→ 资料库工作区")
    pg.fill("#input", "管理资料库")
    pg.click("#sendBtn")
    pg.wait_for_selector("#wsView:not([hidden])", timeout=15000)
    pg.wait_for_selector(".am-card", timeout=15000)
    check("副导航显示资料库管理", "资料库管理" in pg.inner_text("#wsTaskName"))
    check("标题是课程资料与索引", "课程资料与索引" in pg.inner_text("#wsTitle"))
    check("有上传表单", pg.query_selector("#amFile") is not None and
          pg.query_selector("[data-am='upload']") is not None)
    check("列出预置资料", pg.eval_on_selector_all(".am-card", "e=>e.length") >= 10)
    check("预置资料标为课程预置", pg.eval_on_selector_all(".am-src.preset", "e=>e.length") >= 10)
    check("预置资料不显示删除按钮", pg.eval_on_selector_all(".am-card [data-am='del']", "e=>e.length") == 0)

    print("\n【2】上传一份 TXT → 自动建页级索引")
    pg.fill("#amTitle", "教师自检补充资料")
    pg.fill("#amChapter", "第3章 网络安全基础")
    pg.fill("#amSummary", "验证上传、索引与删除链路")
    pg.set_input_files("#amFile", os.path.abspath(TMP))
    pg.click("[data-am='upload']")
    pg.wait_for_selector(".am-msg.ok", timeout=30000)
    msg = pg.inner_text(".am-msg")
    print("      ", msg[:120].replace("\n", " "))
    check("上传成功提示含标题", "教师自检补充资料" in msg)
    check("提示含索引片数", "片索引" in msg)

    c = db()
    row = c.execute("SELECT * FROM asset WHERE title='教师自检补充资料' ORDER BY id DESC LIMIT 1").fetchone()
    aid = row["id"] if row else 0
    chunks = c.execute("SELECT COUNT(*) n FROM chunk WHERE asset_id=?", (aid,)).fetchone()["n"] if aid else 0
    terms = c.execute("SELECT COUNT(*) n FROM chunk_term WHERE chunk_id IN "
                      "(SELECT id FROM chunk WHERE asset_id=?)", (aid,)).fetchone()["n"] if aid else 0
    c.close()
    check("资产已登记", row is not None)
    check("标记为教师上传", row is not None and row["uploader_id"] == 2,
          str(row["uploader_id"]) if row else "")
    check("索引状态 ok", row is not None and row["index_status"] == "ok",
          str(row["index_status"]) if row else "")
    check("生成页级切片", chunks >= 1, str(chunks))
    check("写入倒排词条", terms >= 1, str(terms))
    check("物理文件已落盘", row is not None and
          os.path.exists(os.path.join(ASSETS, row["filename"])))

    # 检索命中：引用定位必须能找到这份新资料，且页码来自 chunk 表
    hits = pg.evaluate("""async (aid) => {
        const r = await fetch('/api/search?q=知安自检标记&asset_id=' + aid);
        return await r.json();
    }""", aid)
    check("检索能命中新资料", hits.get("count", 0) >= 1, json.dumps(hits, ensure_ascii=False)[:120])
    check("命中项带真实页码", bool(hits.get("items")) and
          hits["items"][0].get("page", 0) >= 1, str(hits.get("items", [])[:1]))

    print("\n【3】列表出现「我上传的」与操作按钮")
    pg.wait_for_selector(".am-src.mine", timeout=10000)
    check("标记为「我上传的」", pg.eval_on_selector_all(".am-src.mine", "e=>e.length") >= 1)
    check("出现重建索引按钮", pg.query_selector("[data-am='reindex']") is not None)
    check("出现删除按钮", pg.query_selector("[data-am='del']") is not None)
    pg.screenshot(path="server/preview-assets.png")

    print("\n【4】重建索引")
    pg.click("[data-am='reindex']")
    pg.wait_for_timeout(1200)
    check("重建完成提示", "重建完成" in pg.inner_text("#wsContent"))
    c = db()
    chunks2 = c.execute("SELECT COUNT(*) n FROM chunk WHERE asset_id=?", (aid,)).fetchone()["n"]
    c.close()
    check("切片未重复堆积", chunks2 == chunks, "%d vs %d" % (chunks, chunks2))

    print("\n【5】权限：课程预置资料不可删（接口级）")
    r = pg.evaluate("""async () => {
        const res = await fetch('/api/asset/1?teacher_id=2', {method:'DELETE'});
        return {status: res.status, body: await res.json()};
    }""")
    check("删除预置资料被拒绝", r["status"] == 403, str(r))
    c = db()
    still = c.execute("SELECT COUNT(*) n FROM asset WHERE id=1").fetchone()["n"]
    c.close()
    check("预置资料仍在", still == 1)

    print("\n【6】两步删除自己上传的资料")
    pg.click("[data-am='del']")
    pg.wait_for_timeout(300)
    check("第一次点击只提示确认", "再点一次" in pg.inner_text("[data-am='del']"))
    c = db()
    still2 = c.execute("SELECT COUNT(*) n FROM asset WHERE id=?", (aid,)).fetchone()["n"]
    c.close()
    check("第一次点击未真正删除", still2 == 1)
    pg.click("[data-am='del']")
    pg.wait_for_timeout(1200)
    check("删除成功提示", "已删除" in pg.inner_text("#wsContent"))
    c = db()
    gone = c.execute("SELECT COUNT(*) n FROM asset WHERE id=?", (aid,)).fetchone()["n"]
    chunk_gone = c.execute("SELECT COUNT(*) n FROM chunk WHERE asset_id=?", (aid,)).fetchone()["n"]
    c.close()
    check("资产记录已清除", gone == 0)
    check("切片已同步清理", chunk_gone == 0, str(chunk_gone))
    check("物理文件已删除", row is not None and
          not os.path.exists(os.path.join(ASSETS, row["filename"])))

    print("\n【7】身份隔离：学生不展开资料库管理")
    pg.click("#wsBack"); pg.wait_for_timeout(500)
    pg.click("#userBtn"); pg.wait_for_timeout(300)
    pg.click("[data-act='logout']"); pg.wait_for_timeout(900)
    if pg.query_selector("#email"):
        pg.click(".seg-item[data-role='student']")
        pg.wait_for_timeout(300)
        pg.fill("#email", "student@zhian.edu.cn"); pg.fill("#password", "Zhian2026")
        pg.click("#submitBtn"); pg.wait_for_selector("#mainView:not([hidden])", timeout=15000)
        pg.fill("#input", "管理资料库")
        pg.click("#sendBtn"); pg.wait_for_timeout(2200)
        pg.click("#assetsBtn"); pg.wait_for_timeout(800)
        check("学生看不到「上传资料」按钮", pg.eval_on_selector("#asUpload", "e=>e.hidden"))
        pg.click("[data-close-assets]"); pg.wait_for_timeout(300)
        check("学生端不展开资料库管理",
              pg.eval_on_selector("#wsView", "e=>e.hidden") is True or
              pg.eval_on_selector_all("#wsView:not([hidden]) .am-card", "e=>e.length") == 0)

    real_errs = [e for e in errs if "403" not in e]   # 403 是权限测试故意触发的
    check("无 JS 报错", not real_errs, str(real_errs)[:300])
    b.close()

if os.path.exists(TMP):
    os.remove(TMP)

print("\n通过 %d 项，失败 %d 项" % (ok, fail))
sys.exit(0 if fail == 0 else 1)
