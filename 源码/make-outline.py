# -*- coding: utf-8 -*-
"""生成参赛用「作品大纲文档」（A4，控制在 3 页内）。

用法：python make-outline.py
输出：zhian/知安课程智能体-作品大纲.docx
"""
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = os.path.dirname(os.path.abspath(__file__))
IMG = os.path.join(ROOT, "server")
OUT = os.path.join(ROOT, "知安课程智能体-作品大纲.docx")

FONT = "微软雅黑"
INK = RGBColor(0x1A, 0x1A, 0x1A)
ACCENT = RGBColor(0x1F, 0x38, 0x64)
MUTED = RGBColor(0x59, 0x59, 0x59)

LINK = "https://zhian-course-agent.app.workbuddy.host/?sharecode=I72O3MMH26"


def set_font(run, size=9, bold=False, color=INK, font=FONT):
    run.font.name = font
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    rpr = run._element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.append(fonts)
    fonts.set(qn("w:eastAsia"), font)
    fonts.set(qn("w:ascii"), font)
    fonts.set(qn("w:hAnsi"), font)


def para(space_before=0, space_after=3, line=1.1, align=None, indent=0):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.space_before = Pt(space_before)
    pf.space_after = Pt(space_after)
    pf.line_spacing_rule = WD_LINE_SPACING.MULTIPLE
    pf.line_spacing = line
    pf.first_line_indent = Cm(indent)
    if align is not None:
        p.alignment = align
    return p


def text(content, size=9, bold=False, color=INK, **kw):
    p = para(**kw)
    set_font(p.add_run(content), size, bold, color)
    return p


def h1(num, title):
    p = para(space_before=8, space_after=3)
    set_font(p.add_run(num + "　"), 11, True, ACCENT)
    set_font(p.add_run(title), 11, True, ACCENT)
    # 标题下细线
    pPr = p._element.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")
    bottom.set(qn("w:space"), "2")
    bottom.set(qn("w:color"), "1F3864")
    borders.append(bottom)
    pPr.append(borders)


def h2(title, space_before=5):
    p = para(space_before=space_before, space_after=2)
    set_font(p.add_run(title), 9.5, True, RGBColor(0x2E, 0x54, 0x96))
    return p


def bullet(content, size=9):
    p = para(space_after=1.5, indent=0)
    p.paragraph_format.left_indent = Cm(0.45)
    p.paragraph_format.first_line_indent = Cm(-0.45)
    set_font(p.add_run("· " + content), size)
    return p


def kv(label, value, size=9):
    p = para(space_after=1.5)
    p.paragraph_format.left_indent = Cm(0.45)
    p.paragraph_format.first_line_indent = Cm(-0.45)
    set_font(p.add_run(label + "："), size, True)
    set_font(p.add_run(value), size)
    return p


def shade(cell, hexcolor):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hexcolor)
    tcPr.append(shd)


def table(headers, rows, widths, size=8):
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    for i, h in enumerate(headers):
        cell = t.rows[0].cells[i]
        cell.text = ""
        p = cell.paragraphs[0]
        p.paragraph_format.space_before = Pt(1)
        p.paragraph_format.space_after = Pt(1)
        set_font(p.add_run(h), size, True, ACCENT)
        shade(cell, "E8EEF7")
    for r in rows:
        cells = t.add_row().cells
        for i, v in enumerate(r):
            cells[i].text = ""
            p = cells[i].paragraphs[0]
            p.paragraph_format.space_before = Pt(1)
            p.paragraph_format.space_after = Pt(1)
            p.paragraph_format.line_spacing = 1.05
            set_font(p.add_run(str(v)), size)
    for row in t.rows:
        for i, w in enumerate(widths):
            row.cells[i].width = Cm(w)
    return t


def figure(path, width=12.2, caption=""):
    p = para(space_before=2, space_after=1, align=WD_ALIGN_PARAGRAPH.CENTER)
    p.add_run().add_picture(path, width=Cm(width))
    p.paragraph_format.keep_together = True      # 图不许被分页切开
    p.paragraph_format.keep_with_next = bool(caption)
    if caption:
        c = para(space_after=2, align=WD_ALIGN_PARAGRAPH.CENTER)
        set_font(c.add_run(caption), 7, False, MUTED)
        c.paragraph_format.keep_together = True


def scene(idx, who, title, prompt, points, img, cap, width=12.2):
    head = h2("5.%d　%s｜%s" % (idx, who, title), space_before=5)
    head.paragraph_format.keep_with_next = True
    p = para(space_after=1.5)
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.left_indent = Cm(0.45)
    p.paragraph_format.first_line_indent = Cm(-0.45)
    set_font(p.add_run("提示词："), 9, True)
    set_font(p.add_run("「" + prompt + "」"), 9, False, RGBColor(0x8C, 0x2F, 0x1E))
    p2 = para(space_after=1.5)
    p2.paragraph_format.left_indent = Cm(0.45)
    p2.paragraph_format.first_line_indent = Cm(-0.45)
    p2.paragraph_format.keep_with_next = True
    set_font(p2.add_run("输出："), 9, True)
    set_font(p2.add_run(points), 9)
    figure(os.path.join(IMG, img), width=width, caption=cap)


def add_page_number(section):
    """页脚居中「第 X 页 / 共 N 页」——3 页材料带页码更像正式文档。"""
    footer = section.footer
    p = footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)

    def field(code):
        r = p.add_run()
        set_font(r, 8, False, MUTED)
        fld_begin = OxmlElement("w:fldChar"); fld_begin.set(qn("w:fldCharType"), "begin")
        instr = OxmlElement("w:instrText"); instr.set(qn("xml:space"), "preserve"); instr.text = code
        fld_sep = OxmlElement("w:fldChar"); fld_sep.set(qn("w:fldCharType"), "separate")
        txt = OxmlElement("w:t"); txt.text = "1"
        fld_end = OxmlElement("w:fldChar"); fld_end.set(qn("w:fldCharType"), "end")
        for el in (fld_begin, instr, fld_sep, txt, fld_end):
            r._r.append(el)

    set_font(p.add_run("第 "), 8, False, MUTED)
    field(" PAGE ")
    set_font(p.add_run(" 页 / 共 "), 8, False, MUTED)
    field(" NUMPAGES ")
    set_font(p.add_run(" 页"), 8, False, MUTED)


# ============================================================ 文档
doc = Document()

sec = doc.sections[0]
sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
sec.top_margin = Cm(1.5)
sec.bottom_margin = Cm(1.4)
sec.left_margin = Cm(1.8)
sec.right_margin = Cm(1.8)

style = doc.styles["Normal"]
style.font.name = FONT
style.font.size = Pt(9)
style.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)

add_page_number(sec)

# ---- 标题区
p = para(space_after=1, align=WD_ALIGN_PARAGRAPH.CENTER)
set_font(p.add_run("知安 · 课程智能体"), 19, True, ACCENT)

p = para(space_after=1, align=WD_ALIGN_PARAGRAPH.CENTER)
set_font(p.add_run("面向《网络空间安全技术》课程的对话式教学智能体"), 10.5, False, RGBColor(0x40, 0x40, 0x40))

p = para(space_after=6, align=WD_ALIGN_PARAGRAPH.CENTER)
set_font(p.add_run("作品大纲 ｜ WorkBuddy 平台智能体应用"), 8.5, False, MUTED)

# ---- 一
h1("①", "作品名称与所选赛道")
kv("作品名称", "知安 · 课程智能体")
kv("所选赛道", "智能体应用 · 教育场景")
kv("一句话定位", "把课程资料、题库、作业与学情收进一个对话入口；学生问到哪里就展开哪一步的工作区，教师从出题到学情走同一条链路。")

# ---- 二
h1("②", "解决的核心问题")
text("课程现有 14 份教学资料、300 余道题，学生查一个概念要翻 PDF 找页码，教师备课要反复出题、批作业、估学情。知安用对话承接这些动作："
     "回答必须标注来源章节与页码，练习与命题先给计划再展开工作区，AI 生成的题目必须教师逐题核对才能入库。",
     space_after=2)

# ---- 三
h1("③", "智能体功能模块说明")

h2("3.1　架构：1 个课程总管 + 4 个专题智能体 + 4 类按需工作区")
table(
    ["层级", "组成", "职责"],
    [
        ["入口", "课程总管", "识别学生 / 教师身份，读取任务记录，调度专题智能体，接续上下文"],
        ["专题", "学习辅导 · 复习巩固 · 教师教学辅助 · 实验实训",
         "讲解与比较、回忆辨析与错因续练、备课命题与批阅反馈、实验编排与验证"],
        ["工作区", "阅读 · 作答 · 编辑 · 实验",
         "仅在需要读 / 答 / 改 / 做时展开，智能体移到侧边；区内的选择与提交回流为下一步判断依据"],
        ["底座", "任务与成果", "唯一数据沉淀：一次提问、一组练习、一份作业、一次批阅都可回溯"],
    ],
    widths=[1.6, 6.4, 9.4],
)

h2("3.2　知识库来源")
table(
    ["来源", "内容", "规模"],
    [
        ["教材与讲义", "教材 PDF 与第 1–6 章讲义（PPTX / PDF），页级切片建立索引", "14 份 / 164 MB"],
        ["课程题库", "单选、多选、判断、简答、论述，带知识点、难度、认知层次", "300 余道"],
        ["课程元数据", "章节结构、课程简介、班级开设与作业记录", "—"],
    ],
    widths=[2.6, 10.2, 4.6],
)
text("引用约束：回答末尾列出「回答依据」（章节 + 页码），可点击核对原文；资料不足时给出「转给老师答疑」入口。",
     size=8.5, color=MUTED, space_before=2, space_after=2)

h2("3.3　核心交互流程")
bullet("学生提问 → 总管识别意图 → 学习辅导作答，附「继续学习推荐」与「回答依据」；未解决可一键转给任课教师。")
bullet("需要练习 → 先给练习计划（范围 / 题量）→ 确认后展开作答工作区 → 提交即判分，逐题给错因与解析。")
bullet("教师命题 → 计划卡 → AI 起草并标「AI 生成」→ 逐题核对答案与解析 → 全部核对后入库（后端二次校验，改任何字段自动退回待核）。")
bullet("教师批阅 → 摊开完整选项对照（正确答案 / 学生错选 / 标准答案）→ 修改 AI 草稿后发布反馈。")
bullet("教师看学情 → 班级人数、平均正确率、提交率、需关注学生 → 正确率分布与薄弱知识点 → 直接跳去批阅。")

# ---- 四（另起一页：标题不能与正文被分页拆开）
doc.add_page_break()
h1("④", "WorkBuddy 平台智能体访问链接")
p = para(space_after=2)
set_font(p.add_run(LINK), 9, True, RGBColor(0x1F, 0x4E, 0x9A))
kv("访问方式", "浏览器直接打开。私密分享链接：未携带 sharecode 访问返回 403「链接不完整」，不公开、不被搜索引擎收录")
kv("演示账号", "学生 student@zhian.edu.cn ｜ 教师 teacher@zhian.edu.cn ｜ 密码均为 Zhian2026（建议路径：学生提问 → 练习 → 转老师答疑；教师批阅 → 学情 → 教师审核）")

# ---- 五
h1("⑤", "场景化提示词示例与输出")

scene(1, "学生", "概念追问与来源核对",
      "为什么说 CSRF 是“借用你的身份发请求”？结合 SameSite 讲清楚原理和防护",
      "分点讲清「信任边界」并给出一句话总结；附两张「继续学习推荐」（第 6 章 P19、第 3 章 P28，可打开原文）"
      "与「回答依据」三条页码，末尾留「转给老师答疑」。",
      "doc-a.png", "图 1　回答自带推荐与「回答依据」，点击标签可核对原文（P12 / P28 / P19）")

scene(2, "学生", "按需练习与逐题解析",
      "帮我出 5 道密码学的判断题练练手，我基础一般",
      "计划卡先明确「密码学 · 5 题」；该知识点无判断题时自动降级为同知识点单选题并说明原因；"
      "提交后给出 1/5 正确率、逐题红绿对照与解析，并提示「再练一组」。",
      "doc-b.png", "图 2　提交后逐题判定：错选标红、正确答案标绿，下方给判断依据")

scene(3, "教师", "AI 命题与人工核对门禁",
      "根据第 3 章网络安全基础出一套 XSS 课堂练习，3 道单选题带解析",
      "计划卡锁定章节 / 知识点 / 题型 / 题量；每题标「AI 生成」，顶部显示「已核对 0/3」且入库禁用；"
      "逐题核对后才解锁，改动题干、选项或答案即退回待核；另提示选项集中在 A，建议打乱。",
      "doc-c.png", "图 3　AI 生成标记 + 逐题核对条；未核对完不能入库", width=14.4)

scene(4, "教师", "班级学情诊断",
      "看一下 2302 班这次作业哪里薄弱",
      "24 人、平均正确率 69%、提交率 89%、9 人需关注；正确率分五档；薄弱知识点按错误率排序"
      "（系统安全 36% 最低）；学生明细按需关注排序，可一键去批阅。",
      "doc-d.png", "图 4　班级学情：KPI、正确率分布、薄弱知识点（均标注口径）", width=14.4)

p = para(space_before=4, space_after=0, align=WD_ALIGN_PARAGRAPH.CENTER)
set_font(p.add_run("（全文完）"), 8, False, MUTED)

doc.save(OUT)
print("已生成:", OUT, round(os.path.getsize(OUT) / 1024), "KB")
print("待补：⑤ 场景示例（下一步追加）")
