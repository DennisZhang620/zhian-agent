# -*- coding: utf-8 -*-
"""离线版真机验证（合并入口版）：file:// 直开，不起服务器。
验证：未登录显示登录视图；登录后同页进主界面；身份严格按账号，URL 参数不能覆盖。"""
import pathlib
from urllib.parse import unquote
from playwright.sync_api import sync_playwright

OUT = pathlib.Path(r"E:\WorkBuddy workshop\zhian\离线演示版")
ENTRY = (OUT / "首页.html").as_uri()
STUB = (OUT / "登录.html").as_uri()
REG = (OUT / "注册.html").as_uri()

ok, bad = [], []
def check(name, cond, extra=""):
    (ok if cond else bad).append(name)
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (("  " + str(extra)) if extra and not cond else ""))

def on_login(pg):
    return not pg.evaluate("document.querySelector('#loginView').hidden")

def on_main(pg):
    return not pg.evaluate("document.querySelector('#mainView').hidden")

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    pg = b.new_page(viewport={"width": 1600, "height": 1000})
    errs, failed = [], []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append("console:" + m.text) if m.type == "error" else None)
    pg.on("requestfailed", lambda r: failed.append(r.url[:90]))

    print("== 入口与跳转 ==")
    pg.goto(STUB); pg.wait_for_timeout(1000)
    check("登录.html 自动跳转首页.html", "首页.html" in unquote(pg.url), pg.url[-40:])

    pg.goto(ENTRY); pg.wait_for_timeout(1400)
    check("未登录显示登录视图", on_login(pg) and not on_main(pg))
    check("登录视图标题", "登录知安" in pg.inner_text("h1"), pg.inner_text("h1"))
    check("顶栏操作区隐藏（未登录）", not pg.is_visible("#historyBtn"))
    check("地球图已加载", pg.evaluate("document.querySelector('.globe').naturalWidth") > 0)
    check("file:// 下 localStorage 可用",
          pg.evaluate("(()=>{try{localStorage.setItem('t','1');localStorage.removeItem('t');return true}catch(e){return false}})()"))
    check("演示账号提示已显示", pg.is_visible("#demoHint"))
    check("登录视图上不能打开历史抽屉", (lambda: (pg.keyboard.press("Control+k"), pg.wait_for_timeout(300),
          "is-open" not in (pg.get_attribute("#historyDrawer", "class") or "")))()[2])

    print("== 教师登录 → 同一页进入教师端 ==")
    pg.click('[data-demo="teacher"]'); pg.wait_for_timeout(300)
    check("身份切到教师", pg.get_attribute("#roleSeg", "data-active") == "teacher")
    check("账号已自动填入", pg.input_value("#email") == "teacher@zhian.edu.cn")
    pg.click("#submitBtn"); pg.wait_for_timeout(1800)
    check("同一页进入主界面（URL 不变）", on_main(pg) and not on_login(pg) and "首页.html" in unquote(pg.url))
    check("身份标签为教师端", pg.inner_text("#roleTag") == "教师端", pg.inner_text("#roleTag"))
    check("问候带教师姓氏", "陈老师" in pg.inner_text("#hello"), pg.inner_text("#hello"))
    check("教师端 4 个入口", pg.locator(".qcard").count() == 4, pg.locator(".qcard").count())
    check("输入框占位为教师语气", "备哪一节课" in pg.get_attribute("#input", "placeholder"))
    check("顶栏操作区已显示", pg.is_visible("#historyBtn"))
    pg.screenshot(path=str(OUT / "_shot-merged-teacher.png"))

    print("== 严格身份：URL 参数不得覆盖登录身份 ==")
    pg.goto(ENTRY + "?role=student"); pg.wait_for_timeout(1400)
    check("教师会话 + ?role=student 仍是教师端", on_main(pg) and pg.inner_text("#roleTag") == "教师端",
          pg.inner_text("#roleTag"))
    pg.goto(ENTRY + "?role=teacher"); pg.wait_for_timeout(800)
    check("刷新后会话保持", on_main(pg) and "陈老师" in pg.inner_text("#hello"))

    print("== 历史记录（教师端）==")
    pg.click("#historyBtn"); pg.wait_for_timeout(600)
    check("抽屉已打开", "is-open" in (pg.get_attribute("#historyDrawer", "class") or ""))
    n_all = pg.locator(".hitem").count()
    check("记录已渲染", n_all >= 4, n_all)
    pg.fill("#drSearch", "命题"); pg.wait_for_timeout(400)
    n_hit = pg.locator(".hitem").count()
    check("搜索可过滤", 0 < n_hit < n_all, "%s / %s" % (n_hit, n_all))
    check("关键词已高亮", pg.locator(".hitem mark").count() > 0)
    check("计数同步更新", "找到" in pg.inner_text("#drSub"), pg.inner_text("#drSub"))
    pg.fill("#drSearch", "不存在的关键词zzz"); pg.wait_for_timeout(350)
    check("空结果有提示", pg.locator(".dr-empty").count() == 1)
    pg.fill("#drSearch", ""); pg.wait_for_timeout(250)
    pg.keyboard.press("Escape"); pg.wait_for_timeout(350)
    check("Esc 可关闭抽屉", "is-open" not in (pg.get_attribute("#historyDrawer", "class") or ""))
    pg.screenshot(path=str(OUT / "_shot-merged-history.png"))

    print("== 退出 → 学生登录 → 学生端 ==")
    pg.click("#userBtn"); pg.wait_for_timeout(250)
    pg.click('[data-act="logout"]'); pg.wait_for_timeout(800)
    check("退出后同页回到登录视图", on_login(pg) and not on_main(pg))
    pg.click('[data-demo="student"]'); pg.wait_for_timeout(300)
    pg.click("#submitBtn"); pg.wait_for_timeout(1800)
    check("学生端 3 个入口", pg.locator(".qcard").count() == 3, pg.locator(".qcard").count())
    check("问候为学生语气", pg.inner_text("#hello") == "你好，我是知安。", pg.inner_text("#hello"))
    check("身份标签为学生端", pg.inner_text("#roleTag") == "学生端")
    check("输入框占位为学生语气", "想学什么" in pg.get_attribute("#input", "placeholder"))
    pg.screenshot(path=str(OUT / "_shot-merged-student.png"))

    print("== 严格身份：?role=teacher 不得把学生变成教师 ==")
    pg.goto(ENTRY + "?role=teacher"); pg.wait_for_timeout(1400)
    check("学生会话 + ?role=teacher 仍是学生端", on_main(pg) and pg.inner_text("#roleTag") == "学生端",
          pg.inner_text("#roleTag"))

    print("== 身份不匹配拦截 ==")
    pg.click("#userBtn"); pg.wait_for_timeout(200)
    pg.click('[data-act="logout"]'); pg.wait_for_timeout(700)
    pg.click('[data-demo="student"]'); pg.wait_for_timeout(250)
    pg.click('[data-role="teacher"]'); pg.wait_for_timeout(200)
    pg.click("#submitBtn"); pg.wait_for_timeout(1500)
    toast = pg.inner_text(".toast")
    check("学生账号选教师被拦截", "请切换到「学生」" in toast and on_login(pg), toast)

    print("== 密码错误 ==")
    pg.goto(ENTRY); pg.wait_for_timeout(900)
    pg.fill("#email", "student@zhian.edu.cn"); pg.fill("#password", "wrongpass1")
    pg.click("#submitBtn"); pg.wait_for_timeout(1300)
    check("密码错误提示", "密码不正确" in pg.inner_text(".toast"), pg.inner_text(".toast"))

    print("== 注册链路（回到合并入口）==")
    pg.click("#registerLink"); pg.wait_for_timeout(1000)
    check("跳转到注册页", "注册.html" in unquote(pg.url) and "创建账号" in pg.inner_text("h1"), pg.url[-40:])
    pg.fill("#name1", "周礼"); pg.fill("#email", "newbie@zhian.edu.cn"); pg.fill("#password1", "Zhian2026ok")
    pg.check("#agree"); pg.click("#submitBtn"); pg.wait_for_timeout(1500)
    check("出现注册成功面板", pg.is_visible("#doneView"))
    pg.click("#doneBtn"); pg.wait_for_timeout(1400)
    check("回跳到首页登录视图", "首页.html" in unquote(pg.url) and on_login(pg), pg.url[-40:])
    check("邮箱已预填", pg.input_value("#email") == "newbie@zhian.edu.cn", pg.input_value("#email"))
    check("欢迎提示出现", "注册成功" in pg.inner_text(".toast"), pg.inner_text(".toast"))
    pg.fill("#password", "Zhian2026ok"); pg.click("#submitBtn"); pg.wait_for_timeout(1800)
    check("新学生账号登录进入学生端", on_main(pg) and pg.inner_text("#roleTag") == "学生端")
    check("首页读到新用户姓名",
          pg.evaluate("document.querySelector('#umName').textContent") == "周礼",
          pg.evaluate("document.querySelector('#umName').textContent"))

    print("== 微信弹窗（登录视图）==")
    pg.click("#userBtn"); pg.wait_for_timeout(200)
    pg.click('[data-act="logout"]'); pg.wait_for_timeout(700)
    pg.click("[data-open-wechat]"); pg.wait_for_timeout(1500)
    check("弹窗打开", "is-open" in (pg.get_attribute("#wechatModal", "class") or ""))
    check("二维码已绘制", pg.evaluate(
        "(()=>{const c=document.querySelector('#qrCanvas');const d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;"
        "let n=0;for(let i=0;i<d.length;i+=4){if(d[i]<80)n++;}return n})()") > 500)
    pg.keyboard.press("Escape"); pg.wait_for_timeout(300)

    print("== 对话流（demo 模拟流式） ==")
    pg.goto(ENTRY); pg.wait_for_timeout(1400)
    pg.click('[data-demo="student"]'); pg.wait_for_timeout(300)
    pg.click("#submitBtn"); pg.wait_for_timeout(1800)
    check("学生端就绪", pg.inner_text("#roleTag") == "学生端")

    pg.fill("#input", "什么是SQL注入")
    pg.click("#sendBtn")
    pg.wait_for_timeout(400)
    check("发送后进入对话视图", "is-chat" in (pg.get_attribute("#mainView", "class") or ""))
    check("hero 与卡片已收起", not pg.is_visible("#hello") and not pg.is_visible("#cards"))
    check("输入框仍在底部可见", pg.is_visible("#composer"))
    check("新对话按钮出现", pg.is_visible("#newChatBtn"))
    check("出现用户气泡", pg.locator(".msg-user").count() == 1)
    check("曾出现流式态或已完成", pg.locator(".msg-ai").count() == 1)
    pg.wait_for_timeout(6000)
    ai = pg.inner_text(".msg-ai .bubble")
    check("AI 命中课程知识库（SQL 注入）", "SQL" in ai and "参数化查询" in ai, ai[:60])
    check("流式态已结束", pg.locator(".msg.streaming").count() == 0)
    check("markdown 渲染出列表", pg.locator(".msg-ai .md ul li").count() >= 2)

    pg.fill("#input", "对称加密和非对称加密有什么区别")
    pg.click("#sendBtn"); pg.wait_for_timeout(7000)
    check("第二条对话已发送", pg.locator(".msg-user").count() == 2)
    check("表格渲染成功", pg.locator(".msg-ai table th").count() >= 2,
          pg.locator(".msg-ai table th").count())
    check("代码/行内样式未泄漏原始标记",
          "**" not in pg.inner_text(".msg-ai >> nth=1"), pg.inner_text(".msg-ai >> nth=1")[:40])
    pg.screenshot(path=str(OUT / "_shot-chat-student.png"))

    print("== 会话持久化与历史联动 ==")
    pg.reload(); pg.wait_for_timeout(1600)
    check("刷新后保持登录与主界面", on_main(pg) and pg.inner_text("#roleTag") == "学生端")
    pg.click("#historyBtn"); pg.wait_for_timeout(700)
    check("历史抽屉出现真实会话条目", pg.locator(".hitem[data-cid]").count() >= 1)
    check("条目分类为课程助教", "课程助教" in pg.inner_text("#drList"))
    check("示例标识不再出现", "示例" not in pg.inner_text("#drList"))
    pg.fill("#drSearch", "SQL"); pg.wait_for_timeout(400)
    check("历史搜索命中真实会话", pg.locator(".hitem[data-cid]").count() == 1)
    pg.click(".hitem[data-cid]"); pg.wait_for_timeout(700)
    check("点击历史回到该会话（含两轮对话）", pg.locator(".msg-user").count() == 2 and pg.locator(".msg-ai").count() == 2,
          pg.locator(".msg-user").count())
    check("抽屉已自动关闭", "is-open" not in (pg.get_attribute("#historyDrawer", "class") or ""))
    pg.click("#newChatBtn"); pg.wait_for_timeout(500)
    check("新对话回到首页形态", "is-chat" not in (pg.get_attribute("#mainView", "class") or "") and pg.is_visible("#hello"))

    print("== 教师端对话（教师提示词） ==")
    pg.click("#userBtn"); pg.wait_for_timeout(200)
    pg.click('[data-act="switch"]'); pg.wait_for_timeout(700)
    pg.click('[data-demo="teacher"]'); pg.wait_for_timeout(300)
    pg.click("#submitBtn"); pg.wait_for_timeout(1800)
    check("教师端就绪", pg.inner_text("#roleTag") == "教师端")
    pg.click(".qcard >> nth=0"); pg.wait_for_timeout(6500)
    t_ai = pg.inner_text(".msg-ai .bubble")
    check("教师卡片直接发问并获回复", len(t_ai) > 30, t_ai[:50])
    check("教师「备一节课」返回教学设计（意图优先）",
          "教学设计" in t_ai and "教学目标" in t_ai and "思政" in t_ai, t_ai[:60])
    check("正文数字未被占位符误替换", "undefined" not in t_ai and "45 分钟" in t_ai, t_ai[:60])
    pg.screenshot(path=str(OUT / "_shot-chat-teacher.png"))

    pg.goto(REG); pg.wait_for_timeout(600)
    pg.screenshot(path=str(OUT / "_shot-register.png"))
    pg.goto(ENTRY); pg.wait_for_timeout(1400)
    pg.screenshot(path=str(OUT / "_shot-merged-login.png"))

    print("\nJS 错误:", errs if errs else "无")
    print("资源加载失败:", failed if failed else "无")
    check("无 JS 报错", not errs, errs[:3])
    check("无加载失败", not failed, failed[:3])
    b.close()

print("\n通过 %d 项，失败 %d 项" % (len(ok), len(bad)))
if bad:
    print("失败项：", " | ".join(bad))
