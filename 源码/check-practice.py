# -*- coding: utf-8 -*-
"""学生「按需练习」回归：意图抽取 + 题库范围逐级放宽 + 判分解析。

覆盖两个真实坑：
  ① 口语整句（「5 道密码学的判断题练练手，我基础一般」）被当成知识点关键词 → 必然选题失败
  ② 该知识点没有指定题型时，直接报错而不是换同知识点的题

用法：python check-practice.py   （需要 server 在 8787 运行）
"""
import re
import sys
import time

import requests
from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8")

BASE = "http://127.0.0.1:8787/"
API = "http://127.0.0.1:8787"
ok = 0
bad = []


def check(name, cond, extra=""):
    global ok
    if cond:
        ok += 1
        print("  [PASS] " + name)
    else:
        bad.append(name)
        print("  [FAIL] " + name + ("  -> " + str(extra) if extra else ""))


def login(pg, role="student"):
    pg.goto(BASE, wait_until="networkidle")
    pg.click(".seg-item[data-role='%s']" % role)
    pg.wait_for_timeout(300)
    mail = "student@zhian.edu.cn" if role == "student" else "teacher@zhian.edu.cn"
    pg.fill("#email", mail)
    pg.fill("#password", "Zhian2026")
    pg.click("#submitBtn")
    pg.wait_for_selector("#mainView:not([hidden])", timeout=20000)
    pg.wait_for_timeout(1200)


def main():
    S = requests.Session()
    S.trust_env = False

    # ---------------------------------------------------------- 接口层
    print("\n【1】接口：题型过滤与逐级放宽")
    r = S.post(API + "/api/practice/start",
               json={"count": 5, "kw": "密码学", "qtype": "判断题", "user_id": 1}).json()
    check("「密码学+判断题」不会直接报错", r.get("ok") is not False, r.get("error"))
    if r.get("ok"):
        qs = r.get("questions") or []
        check("降级模式为 drop_qtype", r.get("fallback_mode") == "drop_qtype", r.get("fallback_mode"))
        check("给出人话说明", "没有判断题" in (r.get("note") or ""), r.get("note"))
        check("题量与要求一致", len(qs) == 5, len(qs))
        check("全部换成了单选题", all(q.get("qtype") == "单选题" for q in qs),
              [q.get("qtype") for q in qs])
        check("仍围绕密码学", all("密码" in (q.get("stem") or "") or "密码" in (q.get("knowledge") or "")
                                for q in qs),
              [q.get("knowledge") for q in qs][:3])
        check("题面不含答案", all("answer" not in q for q in qs))

    r2 = S.post(API + "/api/practice/start",
                json={"count": 3, "kw": "网络安全", "qtype": "判断题", "user_id": 1}).json()
    check("精准命中时不做降级", r2.get("fallback_mode") == "exact", r2.get("fallback_mode"))
    check("精准命中全是判断题", all(q.get("qtype") == "判断题" for q in (r2.get("questions") or [])))

    r3 = S.post(API + "/api/practice/start", json={"count": 4, "user_id": 1}).json()
    check("不带条件时按全课程出题", r3.get("ok") and len(r3.get("questions") or []) == 4,
          len(r3.get("questions") or []))

    # ---------------------------------------------------------- 界面层
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)
        pg = b.new_page(viewport={"width": 1500, "height": 940})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        login(pg)

        print("\n【2】界面：口语整句 → 计划卡")
        pg.fill("#input", "帮我出 5 道密码学的判断题练练手，我基础一般")
        pg.click("#sendBtn")
        pg.wait_for_selector(".plan", timeout=30000)
        pg.wait_for_timeout(800)
        plan = pg.inner_text(".plan")
        check("计划卡抽到知识点「密码学」", "密码学" in plan, plan.replace("\n", " | "))
        check("计划卡抽到题型「判断题」", "判断题" in plan)
        check("计划卡抽到题量 5 题", "5 题" in plan)
        check("口语词没有污染知识点", "练练手" not in plan and "基础一般" not in plan)
        check("整句没有被当成关键词", "5密码学" not in plan)

        print("\n【3】界面：展开作答 → 判分与解析")
        pg.click(".plan-go")
        pg.wait_for_selector(".ws-q", timeout=60000)
        pg.wait_for_timeout(2000)
        n = pg.eval_on_selector_all(".ws-q", "e=>e.length")
        check("进入作答工作区", "作答工作区" in pg.inner_text("#wsTitle") or "练习" in pg.inner_text("#wsTitle"),
              pg.inner_text("#wsTitle"))
        check("题目数量与计划一致", n == 5, n)
        side = pg.inner_text("#wsSideBody")
        check("助手说明降级原因", "没有判断题" in side or "同知识点" in side, side[:80])

        cards = pg.query_selector_all(".ws-q")
        for c in cards:
            opts = c.query_selector_all(".ws-opt")
            if opts:
                opts[0].click()
                pg.wait_for_timeout(80)
        pg.click("[data-act='submit']")
        pg.wait_for_timeout(2500)
        body = pg.inner_text("#wsContent")
        check("提交后有本轮结果", "本轮练习结果" in body)
        check("提交后有逐题解析", "解析" in body)
        check("标出正确/错误的选项", pg.eval_on_selector_all(".ws-opt.ok, .ws-opt.bad", "e=>e.length") >= 2,
              pg.eval_on_selector_all(".ws-opt.ok, .ws-opt.bad", "e=>e.length"))

        print("\n【4】界面：不提知识点时按全课程出题")
        pg.click("#wsBack")
        pg.wait_for_timeout(1500)
        if not pg.query_selector("#input"):
            pg.wait_for_timeout(800)
        pg.fill("#input", "我想做点练习")
        pg.click("#sendBtn")
        pg.wait_for_selector(".plan", timeout=30000)
        pg.wait_for_timeout(1200)
        # 对话流里还有上一张计划卡，取最后一张
        plan2 = pg.query_selector_all(".plan")[-1].inner_text()
        check("没提知识点时显示全课程", "全课程" in plan2, plan2.replace("\n", " | ")[:110])
        check("没有把「做点」当知识点", "做点" not in plan2)

        print("\n【5】意图分流：出题 / 查看作业 不能混淆")
        for q, want_plan in [("帮我出 3 道密码学的单选题", True),
                             ("来几道 CSRF 的题目", True),
                             ("看看我的作业", False)]:
            page2 = b.new_page(viewport={"width": 1500, "height": 940})
            page2.goto(BASE, wait_until="networkidle")
            page2.wait_for_timeout(600)
            page2.click(".seg-item[data-role='student']")
            page2.wait_for_timeout(250)
            page2.fill("#email", "student@zhian.edu.cn")
            page2.fill("#password", "Zhian2026")
            page2.click("#submitBtn")
            page2.wait_for_selector("#mainView:not([hidden])", timeout=20000)
            page2.wait_for_timeout(900)
            page2.fill("#input", q)
            page2.click("#sendBtn")
            page2.wait_for_timeout(2800)
            nplans = page2.eval_on_selector_all(".plan", "e=>e.length")
            wst = page2.inner_text("#wsTitle") if page2.query_selector("#wsTitle") \
                and page2.eval_on_selector("#wsTitle", "e=>!!e.offsetParent") else ""
            if want_plan:
                check("「%s」给练习计划" % q, nplans > 0, "plan=%d ws=%s" % (nplans, wst))
            else:
                check("「%s」进我的作业" % q, "作业" in wst, wst)
            page2.close()

        check("无 JS 报错", not errs, errs[:3])
        b.close()

    print("\n结果: %d 通过 / %d 失败" % (ok, len(bad)))
    if bad:
        print("失败项: " + "；".join(bad))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
