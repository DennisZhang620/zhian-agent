# -*- coding: utf-8 -*-
"""学生端 1.2 回归：「回答引用」与「继续学习推荐」必须严格分开。

文档硬约束：同一资料可以承担两种作用，但不能把仅被推荐的材料标成已经使用的证据。
覆盖：SSE 两类标记 / 前端两类卡 / 依据汇总只列真实引用 / 编号全部来自检索 /
      推荐卡可打开阅读工作区 / 会话重载后仍区分 / 教师端不塞推荐 / 无 JS 报错。
"""
import sys, time, json, re, urllib.request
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
        print("  [FAIL] " + name + ("  <- " + str(extra)[:220] if extra else ""))


def api_chat(question, role="student"):
    """直接打 SSE，拿到 sources 帧与完整正文（用于验证服务端两类标记）。"""
    req = urllib.request.Request(
        BASE + "api/llm/chat",
        data=json.dumps({"messages": [{"role": "user", "content": question}],
                         "role": role}).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    sources, body = [], ""
    with urllib.request.urlopen(req, timeout=200) as r:
        for raw in r:
            line = raw.decode("utf-8").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            try:
                obj = json.loads(payload)
            except Exception:
                continue
            if "sources" in obj:
                sources = obj["sources"]
                continue
            delta = (obj.get("choices") or [{}])[0].get("delta", {})
            if delta.get("content"):
                body += delta["content"]
    return sources, body


print("=" * 60)
print("【A】服务端：两类标记与防编造")
src, body = api_chat("包过滤防火墙和状态检测防火墙有什么区别？")
cids = set(re.findall(r"\[\[c:(\d+)\]\]", body))
rids = re.findall(r"\[\[r:(\d+)[|｜]([^\]]*)\]\]", body)
all_ids = {str(s["cid"]) for s in src}
print("      来源 %d 条，正文 %d 字，引用 %d 个编号，推荐 %d 条" %
      (len(src), len(body), len(cids), len(rids)))
check("检索返回来源清单", len(src) >= 2, len(src))
check("回答含 [[c:]] 依据标记", len(cids) >= 1, list(cids)[:6])
check("回答含 [[r:]] 推荐标记（模型或服务端兜底）", len(rids) >= 1, rids[:1])
check("所有引用编号都来自检索结果（无编造）", cids <= all_ids, cids - all_ids)
check("所有推荐编号都来自检索结果（无编造）",
      all(rid in all_ids for rid, _ in rids), [r for r, _ in rids])

# 兜底函数纯逻辑：不重复补、不从已引用里挑、无候选时不硬凑
p = r"E:\WorkBuddy workshop\zhian\server\app.py"
code = open(p, encoding="utf-8").read()
m = re.search(r"^def _reco_fallback\(.*?\n(?=^@app\.route|^def |\Z)", code, re.S | re.M)
ns = {"re": re}
if m:
    exec(m.group(0), ns)
    f = ns["_reco_fallback"]
    sample = [{"cid": 1, "title": "A", "heading": "甲"},
              {"cid": 2, "title": "B", "heading": "乙"},
              {"cid": 3, "title": "C", "heading": ""}]
    check("模型已写推荐时兜底不重复补", f(sample, "正文 [[r:2|看看]]") == "")
    out = f(sample, "正文用了 [[c:1]] 和 [[c:2]]")
    check("兜底只从「未被引用」的来源里挑", "[[r:3|" in out, out)
    check("全部来源都被引用时不硬凑推荐",
          f(sample, "[[c:1]] [[c:2]] [[c:3]]") == "")
    check("兜底推荐带「与当前问题的关系」说明", "相关" in out, out)
else:
    check("能取到 _reco_fallback 源码", False)

print("\n【B】前端：两类卡严格分开")
with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge", headless=True)
    pg = b.new_page(viewport={"width": 1500, "height": 940})
    errs = []
    pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)))
    pg.on("console", lambda m: errs.append("console:" + m.text) if m.type == "error" else None)

    def wait_done(t=180):
        end, calm = time.time() + t, 0
        while time.time() < end:
            if pg.eval_on_selector_all(".msg-ai.streaming", "e=>e.length") == 0:
                calm += 1
                if calm >= 3:
                    return True
            else:
                calm = 0
            pg.wait_for_timeout(900)
        return False

    pg.goto(BASE, wait_until="networkidle")
    pg.fill("#email", "student@zhian.edu.cn")
    pg.fill("#password", "Zhian2026")
    pg.click("#submitBtn")
    pg.wait_for_selector("#mainView:not([hidden])", timeout=15000)

    pg.fill("#input", "包过滤防火墙和状态检测防火墙有什么区别？")
    pg.click("#sendBtn")
    check("流式回答已完成", wait_done(180))

    # 从会话存储里取「最后一条 AI 消息」作为判定基准（不假设当前会话是 list[0]）
    st = pg.evaluate("""() => {
      const all = JSON.parse(localStorage.getItem('zhian.chats.v1') || '{}');
      let best = null;
      Object.keys(all).forEach(k => (all[k] || []).forEach(c => {
        (c.messages || []).forEach(m => {
          if (m.role === 'assistant' && m.content &&
              (!best || (m.ts || 0) >= (best.ts || 0))) best = m;
        });
      }));
      return { sources: (best && best.sources) || [], content: (best && best.content) || '' };
    }""")
    src_ids = {str(s["cid"]) for s in st["sources"]}
    used = set(re.findall(r"\[\[c:(\d+)\]\]", st["content"]))
    reco = set(re.findall(r"\[\[r:(\d+)[|｜]", st["content"]))
    print("      存储：来源 %d，依据 %d，推荐 %d" % (len(src_ids), len(used), len(reco)))

    check("会话存下服务端来源清单", len(src_ids) >= 2, len(src_ids))
    html = pg.eval_on_selector_all(".msg-ai .bubble",
                                   "e=>e.length?e[e.length-1].innerText:''")
    check("正文渲染后不残留原始 [[c:]] 标记", "[[c:" not in html, html[:80])
    check("正文渲染后不残留原始 [[r:]] 标记", "[[r:" not in html, html[:80])

    # ① 回答依据汇总
    check("出现「回答依据」汇总区", pg.eval_on_selector_all(".cite-sum", "e=>e.length") >= 1)
    check("汇总区标题写明可核对原文", "点击核对原文" in (pg.inner_text(".cite-sum-hd") if pg.query_selector(".cite-sum-hd") else ""))
    sum_cids = set(pg.eval_on_selector_all(".cite-sum .cite", "e=>e.map(x=>x.getAttribute('data-cid'))"))
    check("汇总区只列真正被 [[c:]] 引用过的编号", sum_cids <= used, sum_cids - used)
    check("汇总区编号去重（不重复堆芯片）",
          len(sum_cids) == pg.eval_on_selector_all(".cite-sum .cite", "e=>e.length"),
          len(sum_cids))
    check("汇总区编号全部来自检索结果", sum_cids <= src_ids, sum_cids - src_ids)

    # ② 继续学习推荐卡
    n_reco = pg.eval_on_selector_all(".reco-card", "e=>e.length")
    check("出现「继续学习推荐」资源卡", n_reco >= 1, n_reco)
    card_cids = set(pg.eval_on_selector_all(".reco-card", "e=>e.map(x=>x.getAttribute('data-cid'))"))
    check("推荐卡编号来自本轮 [[r:]] 标记", card_cids <= reco, card_cids - reco)
    check("推荐卡编号全部来自检索结果", card_cids <= src_ids, card_cids - src_ids)

    # ③ 硬约束：仅被推荐、没被引用过的资料，绝不能出现在「回答依据」里
    #    （文档允许同一资料承担两种作用，所以「仅推荐」集合可能为空，属正常）
    only_reco = reco - used
    if only_reco:
        check("仅推荐的资料没有被标成回答依据", not (sum_cids & only_reco),
              sorted(sum_cids & only_reco))
    else:
        check("本轮推荐资料均同时被引用（文档允许的双重作用）", True)
    check("依据汇总 ⊆ 真实引用（杜绝把未用材料标成证据）", sum_cids <= used,
          sorted(sum_cids - used))

    # ④ 推荐卡字段（文档 1.3：名称/类型/相关内容/来源信息/与当前问题关系/可打开）
    card = pg.query_selector(".reco-card")
    txt = card.inner_text() if card else ""
    check("推荐卡明确标注「非本次回答依据」", "非本次回答依据" in txt, txt[:100])
    check("推荐卡有资料名称", pg.query_selector(".reco-title") is not None and
          len(pg.inner_text(".reco-title")) > 2)
    check("推荐卡有类型徽章", pg.query_selector(".reco-ico") is not None and
          len(pg.inner_text(".reco-ico")) > 1)
    check("推荐卡有与当前问题的关系说明", len(pg.inner_text(".reco-note")) > 8)
    check("推荐卡有来源位置（页码/幻灯片）",
          ("页" in pg.inner_text(".reco-src")) or ("幻灯片" in pg.inner_text(".reco-src")))
    check("推荐卡有「打开」入口", pg.query_selector(".reco-open") is not None)
    check("推荐卡与依据芯片视觉可区分（暖色卡 vs 蓝芯片）",
          pg.eval_on_selector(".reco-card", "e=>getComputedStyle(e).borderTopColor") !=
          pg.eval_on_selector(".cite", "e=>getComputedStyle(e).borderTopColor"))

    pg.screenshot(path="server/preview-cite.png")

    # ⑤ 点推荐卡 → 打开阅读工作区并定位
    pg.click(".reco-open")
    pg.wait_for_selector("#wsView:not([hidden])", timeout=15000)
    pg.wait_for_timeout(1200)
    check("推荐卡可打开阅读工作区", pg.eval_on_selector("#wsView", "e=>!e.hidden"))
    check("阅读工作区定位到资料页", pg.eval_on_selector_all(".rd-page", "e=>e.length") >= 1)
    pg.click("#wsBack")
    pg.wait_for_timeout(500)

    # ⑥ 会话重载后两类卡仍在（来源随消息持久化）
    pg.reload(wait_until="networkidle")
    pg.wait_for_timeout(1000)
    pg.click("#historyBtn")
    pg.wait_for_timeout(600)
    check("历史抽屉有真实会话", pg.eval_on_selector_all(".hitem[data-cid]", "e=>e.length") >= 1)
    pg.click(".hitem[data-cid]")
    pg.wait_for_timeout(800)
    check("刷新后仍能看到引用芯片", pg.eval_on_selector_all(".cite", "e=>e.length") >= 1)
    check("刷新后仍能看到推荐卡", pg.eval_on_selector_all(".reco-card", "e=>e.length") >= 1)
    check("刷新后仍能看到回答依据汇总", pg.eval_on_selector_all(".cite-sum", "e=>e.length") >= 1)

    print("\n【C】教师端不被塞入学生向推荐")
    src2, body2 = api_chat("防火墙技术怎么讲比较好？", role="teacher")
    check("教师端不出现 [[r:]] 继续学习推荐", "[[r:" not in body2, body2[-120:])
    check("教师端仍可正常使用 [[c:]] 依据", "[[c:" in body2 or len(body2) > 30)

    real = [e for e in errs if "favicon" not in e.lower()]
    check("无 JS 报错", not real, str(real)[:300])
    b.close()

print("\n通过 %d 项，失败 %d 项" % (ok, fail))
sys.exit(0 if fail == 0 else 1)
