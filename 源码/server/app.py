# -*- coding: utf-8 -*-
"""
知安课程智能体 · 参赛期轻后端（Flask + SQLite）
=================================================
职责：
  1. 托管前端静态页面（../zhian-login），访问 / 即合并入口 home.html
  2. /api/auth/register · /api/auth/login   账号注册登录（bcrypt 哈希，SQLite user 表）
  3. /api/assets · /api/assets/<id>/file    课程资产目录与文件下载/预览
  4. /api/questions                         题库查询（来自题库导出.xls 的解析结果）
  5. /api/llm/chat                          大模型转发（Key 放服务端，浏览器碰不到；
                                            未配置 Key 时返回 501，前端自动回退本地演示回复）

启动：python app.py  →  http://127.0.0.1:8787
数据库：同目录 zhian.db（SQLite 单文件，零安装；表结构与 MySQL 兼容，迁移时只换连接层）
LLM Key：环境变量 ZA_SF_KEY，或在同目录新建 config.local.json 写入 {"llm_key": "sk-..."}
         （config.local.json 已在 .gitignore 语义上视为机密，不要上传云盘/仓库）
"""
import json
import os
import random
import re
import sqlite3
import sys
import time
import uuid

import bcrypt
import requests
from flask import Flask, g, jsonify, request, send_file, send_from_directory, Response, stream_with_context

# 打包成 exe 后（PyInstaller 冻结），代码在临时目录里，只有 exe 所在目录可写；
# 因此：数据（zhian.db / assets-lib / config.local.json）一律以 exe 同级目录为准，
# 前端与资源也随 exe 一起放，源码模式下仍沿用 server/ 与 ../zhian-login 的相对位置。
def _pick_port(default=8787):
    """端口来源：ZA_PORT（显式指定）→ PORT（云端平台注入）→ 命令行参数 → 默认 8787。"""
    raw = os.environ.get("ZA_PORT") or os.environ.get("PORT") or ""
    if not raw:
        for a in sys.argv[1:]:
            if a.isdigit():
                raw = a
                break
    try:
        p = int(raw)
        return p if 1 <= p <= 65535 else default
    except Exception:
        return default


PORT = _pick_port()
# 云端（平台注入 PORT）必须绑 0.0.0.0 才能被反向代理访问；本地仍只绑回环，不给局域网开门
HOST = "0.0.0.0" if (os.environ.get("PORT") or os.environ.get("ZA_HOST") == "0.0.0.0") else "127.0.0.1"

FROZEN = bool(getattr(sys, "frozen", False))
if FROZEN:
    BASE_DIR = os.path.dirname(sys.executable)             # exe 所在目录（可写）
    RES_DIR = getattr(sys, "_MEIPASS", BASE_DIR)            # 打包进 exe 的只读资源
    FRONTEND_DIR = os.path.join(BASE_DIR, "zhian-login")
    ASSETS_DIR = os.path.join(BASE_DIR, "assets-lib")
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    RES_DIR = BASE_DIR
    # 发布到云端时 app.py 与 zhian-login 同目录；本地源码仍是 server/ 与 ../zhian-login
    _local_front = os.path.join(BASE_DIR, "zhian-login")
    FRONTEND_DIR = (_local_front if os.path.isdir(_local_front)
                    else os.path.normpath(os.path.join(BASE_DIR, "..", "zhian-login")))
    ASSETS_DIR = os.path.join(BASE_DIR, "assets-lib")
DB_PATH = os.path.join(BASE_DIR, "zhian.db")

app = Flask(__name__, static_folder=None)

# ---------------------------------------------------------------- 数据库

SCHEMA = """
CREATE TABLE IF NOT EXISTS user (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  name          TEXT NOT NULL,
  role          TEXT NOT NULL CHECK(role IN ('student','teacher')),
  status        TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','pending')),
  email         TEXT UNIQUE,
  phone         TEXT UNIQUE,
  password_hash TEXT NOT NULL,
  created_at    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS asset (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  title     TEXT NOT NULL,
  chapter   TEXT NOT NULL,
  kind      TEXT NOT NULL,          -- ppt / pdf / xls / txt
  author    TEXT DEFAULT '',
  filename  TEXT NOT NULL UNIQUE,   -- assets-lib 下的实际文件名
  size      INTEGER NOT NULL,
  summary   TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS question (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  qid        TEXT UNIQUE,           -- 导出文件里的题目ID
  qtype      TEXT,                  -- 单选/多选/判断/简答/论述…
  stem       TEXT,                  -- 已去除 HTML 标签的题干
  options    TEXT,                  -- JSON: [{"key":"A","text":"..."}]
  answer     TEXT,
  analysis   TEXT,
  difficulty TEXT,
  knowledge  TEXT,                  -- 知识点，分号分隔
  chapter    TEXT DEFAULT ''        -- 目录/章节（导出文件可能为空）
);

-- ============ 以下为按《学生端/教师端需求》补充的表 ============

-- 页级切片：引用定位的唯一依据（页码只从这张表来，不接受模型编造）
CREATE TABLE IF NOT EXISTS chunk (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  asset_id INTEGER NOT NULL,
  page     INTEGER NOT NULL,        -- PDF 页码 / PPT 幻灯片号 / TXT 分块序号
  seq      INTEGER NOT NULL DEFAULT 0,
  heading  TEXT DEFAULT '',         -- 该页所属标题（如「2.1 密码学概述」）
  text     TEXT NOT NULL,
  chars    INTEGER NOT NULL DEFAULT 0,
  UNIQUE(asset_id, page, seq)
);
CREATE INDEX IF NOT EXISTS idx_chunk_asset ON chunk(asset_id, page);

-- 中文二元词倒排（FTS5 对中文不切词，这里自己建 bigram 索引）
CREATE TABLE IF NOT EXISTS chunk_term (
  term     TEXT NOT NULL,
  chunk_id INTEGER NOT NULL,
  PRIMARY KEY (term, chunk_id)
);
CREATE INDEX IF NOT EXISTS idx_term ON chunk_term(term);

-- 班级与学生归属（教师端「面向班级发布作业」的前提）
CREATE TABLE IF NOT EXISTS class (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  name       TEXT NOT NULL UNIQUE,
  term       TEXT DEFAULT '',       -- 学期，如 2026-2027-1
  teacher_id INTEGER,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS enrollment (
  class_id INTEGER NOT NULL,
  user_id  INTEGER NOT NULL,
  joined_at INTEGER NOT NULL,
  PRIMARY KEY (class_id, user_id)
);

-- 任务：一次「想学什么/想做什么」的容器，工作区与对话都挂在它上面
CREATE TABLE IF NOT EXISTS task (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id    INTEGER NOT NULL,
  kind       TEXT NOT NULL,         -- read / answer / edit / experiment(预留)
  title      TEXT NOT NULL,
  goal       TEXT DEFAULT '',       -- 计划卡：目标
  plan       TEXT DEFAULT '',       -- 计划卡：环境组成 / 主要操作（JSON）
  status     TEXT NOT NULL DEFAULT 'draft',  -- draft / active / done / archived
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_user ON task(user_id, updated_at);

-- 作答记录（每答一次一条，不覆盖）
CREATE TABLE IF NOT EXISTS attempt (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id     INTEGER,
  user_id     INTEGER NOT NULL,
  question_id INTEGER NOT NULL,
  answer      TEXT DEFAULT '',
  correct     INTEGER,              -- 1/0，主观题为 NULL
  support     TEXT NOT NULL DEFAULT 'independent',  -- independent / hint_general / hint_key / answer_shown
  created_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_attempt_user ON attempt(user_id, question_id);

-- 提示使用记录（学情评价的证据来源）
CREATE TABLE IF NOT EXISTS hint_log (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id     INTEGER,
  user_id     INTEGER NOT NULL,
  question_id INTEGER,
  level       TEXT NOT NULL,        -- general / key / answer
  content     TEXT DEFAULT '',
  created_at  INTEGER NOT NULL
);

-- 作业与题目快照（发布后改题库不影响进行中的作业）
CREATE TABLE IF NOT EXISTS assignment (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  title        TEXT NOT NULL,
  class_id     INTEGER,
  teacher_id   INTEGER NOT NULL,
  due_at       INTEGER,
  open_answer  INTEGER NOT NULL DEFAULT 0,   -- 解析是否开放
  hint_rule    TEXT DEFAULT 'idea',          -- idea / key / none
  snapshot     TEXT NOT NULL DEFAULT '[]',   -- JSON：发布时刻的题目副本
  status       TEXT NOT NULL DEFAULT 'draft',-- draft / published / closed
  created_at   INTEGER NOT NULL
);

-- 反馈（教师确认后才发布给学生）
CREATE TABLE IF NOT EXISTS feedback (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  assignment_id INTEGER,
  student_id    INTEGER NOT NULL,
  question_id   INTEGER,
  correct       INTEGER,
  comment       TEXT DEFAULT '',     -- 教师意见
  ai_draft      TEXT DEFAULT '',     -- AI 草稿，与教师意见分开存
  published_at  INTEGER DEFAULT 0,
  created_at    INTEGER NOT NULL
);

-- 评价建议与版本（教师复核后生效）
CREATE TABLE IF NOT EXISTS evaluation (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  student_id  INTEGER NOT NULL,
  kp          TEXT DEFAULT '',       -- 对应知识点/教学目标
  evidence    TEXT DEFAULT '',       -- 证据类型：explain / answer / variant / experiment
  level       TEXT DEFAULT '',       -- 证据尚不足 / 提示下能完成 / 本次可独立完成 / 变式中能应用
  basis       TEXT DEFAULT '',       -- 依据（原始回答、提示记录）
  reviewer_id INTEGER,
  version     INTEGER NOT NULL DEFAULT 1,
  created_at  INTEGER NOT NULL
);

-- 知识图谱骨架（concept/mechanism/application/experiment，实验节点先留空）
CREATE TABLE IF NOT EXISTS kp (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  name     TEXT NOT NULL UNIQUE,
  kind     TEXT NOT NULL DEFAULT 'concept',  -- concept / mechanism / application / experiment
  chapter  TEXT DEFAULT '',
  summary  TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS kp_edge (
  src    INTEGER NOT NULL,          -- kp.id
  dst    INTEGER NOT NULL,
  rel    TEXT NOT NULL,             -- 关系必须表达具体含义，如「用于构造」「有助于验证」
  PRIMARY KEY (src, dst, rel)
);

-- 教学稿版本（教师端 2.1：确认后才形成可保存、可复用的课程对象）
CREATE TABLE IF NOT EXISTS lesson (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id    INTEGER NOT NULL,
  teacher_id INTEGER NOT NULL,
  version    INTEGER NOT NULL DEFAULT 1,
  data       TEXT NOT NULL,          -- JSON：title/subtitle/sections
  sources    TEXT DEFAULT '[]',      -- 引用来源（页码来自 chunk 表）
  status     TEXT NOT NULL DEFAULT 'confirmed',   -- draft / confirmed
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lesson_teacher ON lesson(teacher_id, created_at);
-- 教学成果复用链（2.4）：只在教师「确认」新成果时写入，保证可追溯
CREATE TABLE IF NOT EXISTS reuse (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  teacher_id  INTEGER NOT NULL,
  source_type TEXT NOT NULL,        -- lesson / question / assignment
  source_id   INTEGER NOT NULL,
  target_type TEXT NOT NULL,
  target_id   INTEGER NOT NULL,
  note        TEXT DEFAULT '',
  created_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reuse_teacher ON reuse(teacher_id, created_at);

-- 学生向老师提问（1.2「资料不足 / 需要老师参与答疑」的落地通道）
-- 只存学生的问题与教师的回复，不进对话正文；回复后学生在「我的提问」可见
CREATE TABLE IF NOT EXISTS ask_teacher (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id    INTEGER NOT NULL,
  class_id   INTEGER DEFAULT 0,
  question   TEXT NOT NULL,
  context    TEXT DEFAULT '',       -- 提问时的场景（本轮问题 / 引用到的资料）
  reply      TEXT DEFAULT '',
  replied_at INTEGER DEFAULT 0,
  replied_by INTEGER DEFAULT 0,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ask_user ON ask_teacher(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_ask_reply ON ask_teacher(replied_at);

-- 轻量标记表（演示数据只种一次，重启不重复写入）
CREATE TABLE IF NOT EXISTS meta (
  k TEXT PRIMARY KEY,
  v TEXT DEFAULT ''
);
"""

# 资产元数据（按 assets-lib 实际文件名登记；启动时校验文件存在并写入 asset 表）
ASSET_META = [
    ("课程简介.txt",                        "课程简介",                    "课程总览",           "txt",  "课程组",   "课程定位、先修要求与三维培养目标"),
    ("教材-网络空间安全导论.pdf",            "网络空间安全导论（教材）",     "教材",               "pdf",  "刘建伟等", "课程主教材，覆盖安全基本理论与技术体系"),
    ("第1章-概述-第一讲.pptx",               "第1章 网络空间安全概述 · 第一讲", "第1章 网络空间安全概述", "ppt", "", "学科全景与基本概念"),
    ("第1章-概述-第二讲.pptx",               "第1章 网络空间安全概述 · 第二讲", "第1章 网络空间安全概述", "ppt", "", "安全威胁与防护体系"),
    ("第1章-概述-第三讲.pptx",               "第1章 网络空间安全概述 · 第三讲", "第1章 网络空间安全概述", "ppt", "", "法律法规与职业规范"),
    ("第2章-2.1密码学概述.pdf",              "第2章 2.1 密码学概述",         "第2章 密码学基础",   "pdf",  "刘建伟", ""),
    ("第2章-2.2密码学基本概念.pdf",          "第2章 2.2 密码学基本概念",     "第2章 密码学基础",   "pdf",  "刘建伟", ""),
    ("第2章-2.3密码学新进展.pdf",            "第2章 2.3 密码学新进展",       "第2章 密码学基础",   "pdf",  "刘建伟", ""),
    ("第3章-网络安全基础（北航刘建伟）.pdf",  "第3章 网络安全基础",           "第3章 网络安全基础", "pdf",  "刘建伟", ""),
    ("第4章-系统安全基础（石文昌）.pptx",     "第4章 系统安全基础",           "第4章 系统安全基础", "ppt",  "石文昌", ""),
    ("第5章-内容安全基础（北航刘建伟）.pdf",  "第5章 内容安全基础（北航版）",  "第5章 内容安全基础", "pdf",  "刘建伟", ""),
    ("第5章-内容安全基础（交大李建华）.pptx", "第5章 内容安全基础（交大版）",  "第5章 内容安全基础", "ppt",  "李建华", ""),
    ("第6章-应用安全基础（西电李晖）.pptx",   "第6章 应用安全基础",           "第6章 应用安全基础", "ppt",  "李晖",   "Web 安全、SQL 注入、XSS 等"),
    ("题库导出.xls",                        "课程题库（264 题导出）",        "题库",               "xls",  "课程组",   "已解析入 question 表，供出题与练习调用"),
]

DEMO_USERS = [
    ("林小舟", "student", "active", "student@zhian.edu.cn", "13800000001", "Zhian2026"),
    ("陈海",   "teacher", "active", "teacher@zhian.edu.cn", "13800000002", "Zhian2026"),
]


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=10)   # 并发写入时别直接报 database is locked
        g.db.execute("PRAGMA journal_mode=WAL")
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _add_cols(db, table, cols):
    """轻量迁移：SQLite 没有 ADD COLUMN IF NOT EXISTS，手动探测。"""
    have = {r[1] for r in db.execute("PRAGMA table_info(%s)" % table)}
    for name, decl in cols:
        if name not in have:
            db.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, name, decl))


def migrate(db):
    # 资料：索引状态（pending / ok / image_only / failed）、页数、上传来源
    _add_cols(db, "asset", [
        ("index_status", "TEXT DEFAULT 'pending'"),
        ("page_count", "INTEGER DEFAULT 0"),
        ("indexed_at", "INTEGER DEFAULT 0"),
        ("uploader_id", "INTEGER DEFAULT 0"),   # 0 = 随课程预置，>0 = 教师上传
        ("mime", "TEXT DEFAULT ''"),
    ])
    # 作答记录补 assignment_id（作业作答与自主练习分开统计）
    _add_cols(db, "attempt", [
        ("assignment_id", "INTEGER DEFAULT 0"),
    ])
    # 题目：教师端 2.2 要求核对「版本、来源、适用对象、审核人、状态」
    # 课程管理员标记（教师审核入口只对管理员开放）
    _add_cols(db, "user", [
        ("is_admin", "INTEGER DEFAULT 0"),
    ])
    _add_cols(db, "question", [
        ("version", "INTEGER DEFAULT 1"),
        ("source_type", "TEXT DEFAULT 'import'"),   # import / generated / manual
        ("audience", "TEXT DEFAULT ''"),
        ("reviewer_id", "INTEGER DEFAULT 0"),
        ("status", "TEXT DEFAULT 'published'"),     # draft / pending / published
        ("created_at", "INTEGER DEFAULT 0"),
    ])


def init_db():
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row        # _seed_class 等按列名取值，必须和 get_db 一致
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    migrate(db)
    # 演示账号种子（仅当 user 表为空时）
    if db.execute("SELECT COUNT(*) c FROM user").fetchone()[0] == 0:
        for name, role, status, email, phone, pwd in DEMO_USERS:
            db.execute(
                "INSERT INTO user(name,role,status,email,phone,password_hash,created_at) VALUES(?,?,?,?,?,?,?)",
                (name, role, status, email, phone,
                 bcrypt.hashpw(pwd.encode(), bcrypt.gensalt()).decode(), int(time.time())))
    # 资产登记（按文件名校验，缺文件只警告不中断）
    for filename, title, chapter, kind, author, summary in ASSET_META:
        path = os.path.join(ASSETS_DIR, filename)
        if not os.path.exists(path):
            print("  [warn] 资产缺文件:", filename)
            continue
        size = os.path.getsize(path)
        db.execute(
            """INSERT INTO asset(title,chapter,kind,author,filename,size,summary)
               VALUES(?,?,?,?,?,?,?)
               ON CONFLICT(filename) DO UPDATE SET
                 title=excluded.title, chapter=excluded.chapter, kind=excluded.kind,
                 author=excluded.author, size=excluded.size, summary=excluded.summary""",
            (title, chapter, kind, author, filename, size, summary))
    # 防御：班级被删除后可能留下孤儿选课记录，会让新班级人数虚高
    db.execute("DELETE FROM enrollment WHERE class_id NOT IN (SELECT id FROM class)")
    # 演示环境：陈海老师是课程管理员（教师注册审核入口对他开放）
    db.execute("UPDATE user SET is_admin=1 WHERE email='teacher@zhian.edu.cn' AND role='teacher'")
    # 演示班级（教师+学生关联），作业功能依赖它
    try:
        _seed_class(db)
        _seed_demo_roster(db)      # 演示班 2302：让学情/批阅有真实分布（只种一次）
    except Exception as e:
        print("  [warn] 班级种子失败:", e)
    db.commit()
    db.close()


# ---------------------------------------------------------------- 工具

EMAIL_RE = re.compile(r"^[\w.+-]+@[\w-]+\.[\w.]+$")
PHONE_RE = re.compile(r"^1\d{10}$")


def user_json(row):
    keys = row.keys()
    return {"id": row["id"], "name": row["name"], "role": row["role"],
            "status": row["status"], "email": row["email"], "phone": row["phone"],
            "is_admin": bool(row["is_admin"]) if "is_admin" in keys else False}


def is_admin(db, uid):
    if not uid:
        return False
    row = db.execute("SELECT is_admin FROM user WHERE id=?", (uid,)).fetchone()
    return bool(row and row["is_admin"])


def user_class(db, uid):
    """学生当前所在班级（含任课教师姓名），没有则返回 None。"""
    row = db.execute(
        "SELECT c.id,c.name,c.term,c.teacher_id,u.name teacher_name "
        "FROM enrollment e JOIN class c ON c.id=e.class_id "
        "LEFT JOIN user u ON u.id=c.teacher_id "
        "WHERE e.user_id=? ORDER BY e.joined_at, c.id LIMIT 1", (uid,)).fetchone()
    return dict(row) if row else None


def teacher_classes(db, tid):
    return [dict(r) for r in db.execute(
        "SELECT c.id,c.name,c.term,"
        "(SELECT COUNT(*) FROM enrollment e WHERE e.class_id=c.id) students "
        "FROM class c WHERE c.teacher_id=? ORDER BY c.id", (tid,))]


def err(msg, code=400):
    return jsonify({"ok": False, "error": msg}), code


_TRUE_WORDS = ("对", "正确", "是", "TRUE", "T", "√")
_FALSE_WORDS = ("错", "错误", "否", "FALSE", "F", "×")


def answer_key(answer, options):
    """把标准答案归一成选项 key（A/B/C/D）。

    题库里判断题的答案常写成「对 / 错」，选项却是 A=对、B=错。
    直接按字符串比会把所有判断题判成错，这里统一映射到选项 key；
    找不到对应项时原样返回，避免掩盖真正的数据问题。
    """
    ans = str(answer or "").strip()
    if not ans:
        return ""
    up = ans.upper()
    opts = options or []
    keys = [str(o.get("key", "")).strip().upper() for o in opts]
    if up in keys:
        return up
    for o in opts:                              # 答案写的是选项文本
        if str(o.get("text", "")).strip().upper() == up:
            return str(o.get("key", "")).strip().upper()
    words = _TRUE_WORDS if up in [w.upper() for w in _TRUE_WORDS] else (
        _FALSE_WORDS if up in [w.upper() for w in _FALSE_WORDS] else ())
    if words:
        for o in opts:                          # 对/错 → A=对 / B=错
            if str(o.get("text", "")).strip().upper() in [w.upper() for w in words]:
                return str(o.get("key", "")).strip().upper()
    return up


# ---------------------------------------------------------------- 静态前端

@app.route("/")
def index():
    return send_from_directory(FRONTEND_DIR, "home.html")


@app.route("/<path:filename>")
def static_files(filename):
    return send_from_directory(FRONTEND_DIR, filename)


@app.route("/assets/<path:filename>")
def frontend_assets(filename):
    return send_from_directory(os.path.join(FRONTEND_DIR, "assets"), filename)


# ---------------------------------------------------------------- 健康检查

@app.route("/api/ping")
def ping():
    return jsonify({"ok": True, "name": "zhian-server", "ts": int(time.time())})


# ---------------------------------------------------------------- 认证

@app.route("/api/auth/register", methods=["POST"])
def register():
    d = request.get_json(force=True, silent=True) or {}
    name = (d.get("name") or "").strip()
    role = d.get("role")
    email = (d.get("email") or "").strip().lower() or None
    phone = (d.get("phone") or "").strip() or None
    password = d.get("password") or ""

    if not name:
        return err("请填写姓名")
    if role not in ("student", "teacher"):
        return err("请选择身份")
    if not email and not phone:
        return err("请填写邮箱或手机号")
    if email and not EMAIL_RE.match(email):
        return err("邮箱格式不正确")
    if phone and not PHONE_RE.match(phone):
        return err("手机号格式不正确")
    if len(password) < 8 or not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        return err("密码至少 8 位，且需同时包含字母和数字")

    db = get_db()
    if email and db.execute("SELECT 1 FROM user WHERE email=?", (email,)).fetchone():
        return err("该邮箱已注册，可直接登录", 409)
    if phone and db.execute("SELECT 1 FROM user WHERE phone=?", (phone,)).fetchone():
        return err("该手机号已注册，可直接登录", 409)

    # 班级归属：学生必须选班（或登录后补选），教师注册即带自己的班
    cid = int(d.get("class_id") or 0)
    cname = (d.get("class_name") or "").strip()
    now = int(time.time())
    if role == "student" and cid:
        if not db.execute("SELECT 1 FROM class WHERE id=?", (cid,)).fetchone():
            return err("所选班级不存在，请重新选择", 404)

    status = "pending" if role == "teacher" else "active"
    cur = db.execute(
        "INSERT INTO user(name,role,status,email,phone,password_hash,created_at) VALUES(?,?,?,?,?,?,?)",
        (name, role, status, email, phone,
         bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode(), now))
    uid = cur.lastrowid

    if role == "student" and cid:
        db.execute("INSERT OR IGNORE INTO enrollment(class_id,user_id,joined_at) VALUES(?,?,?)",
                   (cid, uid, now))
    if role == "teacher":
        if not cname:
            db.rollback()
            return err("请填写任教班级名称")
        exist = db.execute("SELECT id,teacher_id FROM class WHERE name=?", (cname,)).fetchone()
        if exist:
            if exist["teacher_id"] and int(exist["teacher_id"]) != uid:
                db.rollback()
                return err("「" + cname + "」已归属其他教师，请确认班级名称", 409)
            db.execute("UPDATE class SET teacher_id=? WHERE id=?", (uid, exist["id"]))
        else:
            db.execute("INSERT INTO class(name,term,teacher_id,created_at) VALUES(?,?,?,?)",
                       (cname, "2026-2027-1", uid, now))

    db.commit()
    row = db.execute("SELECT * FROM user WHERE id=?", (uid,)).fetchone()
    out = user_json(row)
    if role == "student":
        out["class"] = user_class(db, uid)
    else:
        out["classes"] = teacher_classes(db, uid)
    return jsonify({"ok": True, "user": out,
                    "message": "注册已提交，待课程管理员审核后即可登录" if status == "pending" else "注册成功"})


@app.route("/api/auth/login", methods=["POST"])
def login():
    d = request.get_json(force=True, silent=True) or {}
    account = (d.get("account") or "").strip().lower()
    password = d.get("password") or ""
    role = d.get("role")

    if not account or not password:
        return err("请输入账号和密码")

    db = get_db()
    if EMAIL_RE.match(account):
        row = db.execute("SELECT * FROM user WHERE email=?", (account,)).fetchone()
    elif PHONE_RE.match(account):
        row = db.execute("SELECT * FROM user WHERE phone=?", (account,)).fetchone()
    else:
        return err("账号需为邮箱或手机号")
    if not row:
        return err("账号不存在，请先注册", 404)
    if not bcrypt.checkpw(password.encode(), row["password_hash"].encode()):
        return err("密码不正确", 401)
    if role and row["role"] != role:
        label = "教师" if row["role"] == "teacher" else "学生"
        return err("该账号是%s账号，请切换到「%s」身份登录" % (label, label), 403)
    if row["status"] == "pending":
        return err("教师账号待课程管理员审核，通过后才能登录", 403)
    out = user_json(row)
    if row["role"] == "student":
        out["class"] = user_class(db, row["id"])
    else:
        out["classes"] = teacher_classes(db, row["id"])
    return jsonify({"ok": True, "user": out})


@app.route("/api/admin/teachers")
def pending_teachers():
    """待审核教师列表（仅课程管理员可见）。同时带上申请时填的任教班级。"""
    db = get_db()
    aid = int(request.args.get("admin_id") or 0)
    if not is_admin(db, aid):
        return err("只有课程管理员可以查看教师审核", 403)
    rows = db.execute(
        "SELECT id,name,email,phone,created_at,status FROM user "
        "WHERE role='teacher' AND status='pending' ORDER BY created_at").fetchall()
    items = []
    for r in rows:
        d = dict(r)
        d["classes"] = teacher_classes(db, r["id"])
        items.append(d)
    active = db.execute(
        "SELECT id,name,email,created_at FROM user "
        "WHERE role='teacher' AND status='active' ORDER BY id DESC LIMIT 10").fetchall()
    return jsonify({"ok": True, "pending": items, "active": [dict(r) for r in active],
                    "admin_id": aid})


@app.route("/api/admin/teachers/<int:uid>/approve", methods=["POST"])
def approve_teacher(uid):
    d = request.get_json(force=True, silent=True) or {}
    db = get_db()
    aid = int(d.get("admin_id") or request.args.get("admin_id") or 0)
    if not is_admin(db, aid):
        return err("只有课程管理员可以审核教师", 403)
    cur = db.execute("UPDATE user SET status='active' WHERE id=? AND role='teacher' AND status='pending'",
                     (uid,))
    db.commit()
    if cur.rowcount == 0:
        return err("未找到待审核的教师", 404)
    return jsonify({"ok": True})


@app.route("/api/admin/teachers/<int:uid>/reject", methods=["POST"])
def reject_teacher(uid):
    """驳回 = 删除这条待审申请（同时清掉他注册时认领的、还没有学生的班级）。"""
    d = request.get_json(force=True, silent=True) or {}
    db = get_db()
    aid = int(d.get("admin_id") or request.args.get("admin_id") or 0)
    if not is_admin(db, aid):
        return err("只有课程管理员可以审核教师", 403)
    row = db.execute("SELECT id,name FROM user WHERE id=? AND role='teacher' AND status='pending'",
                     (uid,)).fetchone()
    if not row:
        return err("未找到待审核的教师", 404)
    db.execute("DELETE FROM enrollment WHERE user_id=?", (uid,))
    for c in db.execute("SELECT id FROM class WHERE teacher_id=?", (uid,)).fetchall():
        n = db.execute("SELECT COUNT(*) c FROM enrollment WHERE class_id=?", (c["id"],)).fetchone()["c"]
        if n == 0:
            db.execute("DELETE FROM class WHERE id=?", (c["id"],))
        else:
            db.execute("UPDATE class SET teacher_id=0 WHERE id=?", (c["id"],))
    db.execute("DELETE FROM user WHERE id=?", (uid,))
    db.commit()
    return jsonify({"ok": True, "name": row["name"]})


# ---------------------------------------------------------------- 资产

@app.route("/api/assets")
def assets():
    db = get_db()
    rows = db.execute("SELECT * FROM asset ORDER BY id").fetchall()
    chapters = []
    seen = {}
    for r in rows:
        ch = r["chapter"]
        if ch not in seen:
            seen[ch] = {"chapter": ch, "items": []}
            chapters.append(seen[ch])
        seen[ch]["items"].append({
            "id": r["id"], "title": r["title"], "kind": r["kind"],
            "author": r["author"], "size": r["size"], "summary": r["summary"],
            "index_status": r["index_status"], "page_count": r["page_count"] or 0,
        })
    return jsonify({"ok": True, "total": len(rows), "chapters": chapters})


# ---------------------------------------------------------------- 检索与引用

CJK_RE = re.compile("[\u4e00-\u9fa5]+")
STOP_BIGRAMS = {
    "的是", "了这", "这个", "我们", "可以", "什么", "怎么", "如何", "以及",
    "并且", "但是", "因为", "所以", "如果", "那么", "这些", "那些", "一下",
}


def query_terms(q):
    """与 build_index.py 保持一致的切词口径，检索才能命中。"""
    terms = set()
    for seg in CJK_RE.findall(q or ""):
        for i in range(len(seg) - 1):
            g = seg[i:i + 2]
            if g not in STOP_BIGRAMS:
                terms.add(g)
    for w in re.findall(r"[A-Za-z][A-Za-z0-9_\-]{1,}", q or ""):
        terms.add(w.lower())
    return terms


def search_chunks(q, limit=8, asset_id=None):
    """二元词倒排命中 → 按命中密度排序。返回结果自带页码，可直接做引用。"""
    db = get_db()
    terms = list(query_terms(q))
    if not terms:
        return []
    marks = ",".join("?" * len(terms))
    sql = ("SELECT c.id cid, c.asset_id aid, c.page page, c.heading heading, c.text text, "
           "       a.title title, a.kind kind, a.chapter chapter, COUNT(*) hits "
           "FROM chunk_term t JOIN chunk c ON c.id=t.chunk_id JOIN asset a ON a.id=c.asset_id "
           "WHERE t.term IN (" + marks + ") ")
    args = list(terms)
    if asset_id:
        sql += "AND c.asset_id=? "
        args.append(asset_id)
    sql += "GROUP BY c.id ORDER BY hits * 1.0 / (c.chars + 60) DESC LIMIT ?"
    args.append(limit)

    out = []
    for r in db.execute(sql, args).fetchall():
        out.append({
            "cid": r["cid"], "asset_id": r["aid"], "page": r["page"],
            "heading": r["heading"], "title": r["title"], "kind": r["kind"],
            "chapter": r["chapter"], "hits": r["hits"],
            "snippet": make_snippet(r["text"], terms),
        })
    return out


def make_snippet(text, terms, width=90):
    """截取命中位置附近的一段，供前端显示与模型引用。"""
    low = text.lower()
    pos = -1
    for t in terms:
        p = low.find(t.lower())
        if p >= 0 and (pos < 0 or p < pos):
            pos = p
    if pos < 0:
        pos = 0
    start = max(0, pos - width // 2)
    end = min(len(text), start + width * 2)
    s = re.sub(r"\s+", " ", text[start:end]).strip()
    return ("…" if start > 0 else "") + s + ("…" if end < len(text) else "")


@app.route("/api/search")
def api_search():
    q = (request.args.get("q") or "").strip()
    if not q:
        return err("q 不能为空")
    limit = min(int(request.args.get("limit") or 8), 20)
    aid = request.args.get("asset_id")
    rows = search_chunks(q, limit=limit, asset_id=int(aid) if aid else None)
    return jsonify({"ok": True, "q": q, "count": len(rows), "items": rows})


@app.route("/api/assets/<int:aid>/toc")
def asset_toc(aid):
    """目录：按 heading 归并，给出该标题首次出现的页。"""
    db = get_db()
    asset = db.execute("SELECT id,title,kind,page_count,index_status FROM asset WHERE id=?", (aid,)).fetchone()
    if not asset:
        return err("资料不存在", 404)
    rows = db.execute(
        "SELECT heading, MIN(page) p, COUNT(*) c FROM chunk "
        "WHERE asset_id=? AND heading<>'' GROUP BY heading ORDER BY p", (aid,)).fetchall()
    return jsonify({
        "ok": True,
        "asset": dict(asset),
        "toc": [{"heading": r["heading"], "page": r["p"], "pages": r["c"]} for r in rows],
    })


@app.route("/api/assets/<int:aid>/pages")
def asset_pages(aid):
    """正文：按页返回切片内容，供阅读工作区渲染与选中提问。"""
    db = get_db()
    asset = db.execute("SELECT id,title,kind,page_count,index_status FROM asset WHERE id=?", (aid,)).fetchone()
    if not asset:
        return err("资料不存在", 404)
    page = int(request.args.get("page") or 1)
    row = db.execute(
        "SELECT page,heading,text FROM chunk WHERE asset_id=? AND page=?", (aid, page)).fetchone()
    total = asset["page_count"] or 0
    return jsonify({
        "ok": True, "asset": dict(asset), "page": page,
        "total": total,
        "heading": row["heading"] if row else "",
        "text": row["text"] if row else "",
        "has_text": bool(row),
    })


@app.route("/api/assets/<int:aid>/file")
def asset_file(aid):
    db = get_db()
    row = db.execute("SELECT * FROM asset WHERE id=?", (aid,)).fetchone()
    if not row:
        return err("资产不存在", 404)
    path = os.path.join(ASSETS_DIR, row["filename"])
    if not os.path.exists(path):
        return err("文件缺失", 404)
    # pdf 用浏览器内置阅读器内嵌；pptx 由前端引擎直接读取原文件渲染，也需要内联
    inline = row["kind"] in ("pdf", "txt", "ppt")
    return send_file(path, as_attachment=not inline, download_name=row["filename"])


# ---------------------------------------------------------------- 复习巩固

REVIEW_STAGES = {
    1: ("第一步 · 先回忆",
        "【本步只做一件事】向学生提出 1~2 个「回忆型」问题，让学生先自己说，不要给出答案、不要解释、不要罗列要点。"
        "问题要具体可回答（例如「不看资料，说说判断依据是什么」），并说明回答后你会一起对照检查。"
        "输出控制在 120 字以内，不要用标题和表格。"),
    2: ("第二步 · 再反馈",
        "【本步只做一件事】针对学生刚才的回答给出反馈：先说清哪部分理解到位，再指出还缺的条件或混在一起的概念。"
        "不要一次性把完整答案倒出来，只补到「学生知道下一步该补什么」为止。可以引用课程资料，引用时用 [[c:编号]]。"
        "输出控制在 200 字以内。"),
    3: ("第三步 · 补遗漏",
        "【本步只做一件事】结合课程资料补齐学生遗漏的条件与依据，讲清「为什么是这样」而不是只列结论。"
        "必须依托检索到的原文，引用时用 [[c:编号]]；资料里没有的内容直接说明「课程资料中未找到」，不要编造。"
        "输出控制在 260 字以内。"),
    4: ("第四步 · 再应用",
        "【本步只做一件事】给出一道「换个情境」的应用题，用来检验刚才补的遗漏是否真的用得上。"
        "必须写成具体情境（谁、在什么条件下、要达成什么目标）+ 一句请学生判断或选择的问题，"
        "例如「某医院要长期归档电子病历，既要防篡改又要可追责，应主要依赖哪类密码技术」。"
        "严禁再问「分为哪几类」「有哪些」这类概念复述题；即使学生只回了「明白了」「好的」，也直接出情境题。"
        "只出题，不要给答案；结尾提示学生可以口述作答，也可以点「进入作答工作区」做几道题。输出控制在 140 字以内。"),
}


@app.route("/api/review/start", methods=["POST"])
def review_start():
    """开启一次复习：建任务、给出上次进度，便于「从原问题继续」。"""
    d = request.get_json(force=True, silent=True) or {}
    topic = (d.get("topic") or "").strip() or "综合复习"
    uid = int(d.get("user_id") or 0)
    db = get_db()
    now = int(time.time())

    prev = db.execute(
        "SELECT id,title,goal,updated_at FROM task WHERE user_id=? AND kind='review' "
        "ORDER BY updated_at DESC LIMIT 1", (uid,)).fetchone()

    cur = db.execute(
        "INSERT INTO task(user_id,kind,title,goal,plan,status,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (uid, "review", "复习 · " + topic, topic,
         json.dumps({"stage": 1, "topic": topic}, ensure_ascii=False),
         "active", now, now))
    db.commit()
    return jsonify({
        "ok": True, "task_id": cur.lastrowid, "topic": topic,
        "last": (dict(prev) if prev else None),
    })


@app.route("/api/review/step", methods=["POST"])
def review_step():
    """记录复习推进到第几步（真实活动留痕，供学情与下次接续使用）。"""
    d = request.get_json(force=True, silent=True) or {}
    tid = int(d.get("task_id") or 0)
    stage = int(d.get("stage") or 1)
    if not tid:
        return err("task_id 不能为空")
    db = get_db()
    row = db.execute("SELECT plan FROM task WHERE id=?", (tid,)).fetchone()
    plan = {}
    try:
        plan = json.loads(row["plan"] or "{}") if row else {}
    except Exception:
        plan = {}
    plan["stage"] = stage
    db.execute("UPDATE task SET plan=?, updated_at=? WHERE id=?",
               (json.dumps(plan, ensure_ascii=False), int(time.time()), tid))
    db.commit()
    return jsonify({"ok": True})


# ---------------------------------------------------------------- 学习记录

@app.route("/api/records")
def records():
    """学习记录：只返回真实发生的任务与作答，不做任何推断。

    完成状态取自 task 表，正确率取自作答记录；
    单次答对只作为「本次正确」，不据此推断章节掌握（对应学生端 1.6 / 1.7 的要求）。
    """
    uid = int(request.args.get("user_id") or 0)
    db = get_db()

    tasks = db.execute(
        "SELECT id,kind,title,status,created_at,updated_at FROM task "
        "WHERE user_id=? ORDER BY updated_at DESC LIMIT 8", (uid,)).fetchall()

    stat = db.execute(
        "SELECT COUNT(*) n, SUM(correct=1) r, SUM(correct=0) w FROM attempt WHERE user_id=?",
        (uid,)).fetchone()
    total = stat["n"] or 0
    right = stat["r"] or 0
    wrong = stat["w"] or 0

    # 最近答错的题（同一题只留最后一次）
    wrong_rows = db.execute(
        "SELECT a.question_id, a.created_at, q.stem, q.knowledge, q.difficulty "
        "FROM attempt a JOIN question q ON q.id=a.question_id "
        "WHERE a.user_id=? AND a.correct=0 AND a.id IN ("
        "  SELECT MAX(id) FROM attempt WHERE user_id=? AND correct=0 GROUP BY question_id"
        ") ORDER BY a.created_at DESC LIMIT 5", (uid, uid)).fetchall()

    # 参与情况：访问过的资料（引用+阅读都会落在这里的话另有表；这里用任务种类近似）
    last_review = db.execute(
        "SELECT id,title,plan,updated_at FROM task WHERE user_id=? AND kind='review' "
        "ORDER BY updated_at DESC LIMIT 1", (uid,)).fetchone()

    kinds = db.execute(
        "SELECT kind, COUNT(*) c FROM task WHERE user_id=? GROUP BY kind", (uid,)).fetchall()

    return jsonify({
        "ok": True,
        "tasks": [dict(t) for t in tasks],
        "attempts": {"total": total, "right": right, "wrong": wrong,
                     "rate": (round(right * 100.0 / (right + wrong)) if (right + wrong) else None)},
        "wrong": [dict(w) for w in wrong_rows],
        "byKind": {k["kind"]: k["c"] for k in kinds},
        "lastReview": (dict(last_review) if last_review else None),
    })


# ---------------------------------------------------------------- 提示与学情

# 四级支持条件（学生端 1.7.2）：等级越高，越不能算独立完成
SUPPORT_LABEL = {
    "independent": "独立完成",
    "hint_general": "一般思路提示下完成",
    "hint_key": "关键步骤提示下完成",
    "answer_shown": "已看答案，需变式验证",
}
HINT_LEVEL = {1: "hint_general", 2: "hint_key", 3: "answer_shown"}
SUPPORT_RANK = {"independent": 0, "hint_general": 1, "hint_key": 2, "answer_shown": 3}


def _strip_answer(text, answer, options):
    """把解析里的答案字母抹掉，避免「提示」等于泄题。"""
    if not text:
        return ""
    out = text
    for o in (options or []):
        k = str(o.get("key") or "")
        if k:
            out = out.replace("正确答案是 " + k, "").replace("答案是" + k, "")
    out = re.sub(r"[（(]?\s*答案\s*[:：]\s*[A-D]+\s*[)）]?", "", out)
    return out.strip()


@app.route("/api/practice/hint", methods=["POST"])
def practice_hint():
    """按档给提示并留痕。三档：1 一般思路 / 2 关键步骤 / 3 看答案。"""
    d = request.get_json(force=True, silent=True) or {}
    qid = int(d.get("question_id") or 0)
    level = int(d.get("level") or 1)
    tid = int(d.get("task_id") or 0)
    uid = int(d.get("user_id") or 0)
    if level not in HINT_LEVEL:
        return err("level 只能是 1/2/3")

    db = get_db()
    row = db.execute("SELECT * FROM question WHERE id=?", (qid,)).fetchone()
    if not row:
        return err("题目不存在", 404)
    opts = json.loads(row["options"] or "[]")
    knowledge = (row["knowledge"] or "本知识点").split(";")[0]
    analysis = row["analysis"] or ""

    if level == 1:
        content = ("这道题考的是「%s」。先想清楚题目给的是什么场景、要你判断的是哪一步，"
                   "再把明显不符合场景的选项排除掉。" % knowledge)
    elif level == 2:
        key = _strip_answer(analysis, row["answer"], opts)
        if key:
            first = re.split(r"[。；;]", key)[0].strip()
            content = "关键步骤：" + first[:80] + "。剩下的按这个思路自己判断。"
        else:
            content = ("关键步骤：先确定题干里的对象属于哪一类（%s），"
                       "再看每个选项描述的操作对象是否与之匹配。" % knowledge)
    else:
        content = "正确答案是 %s。%s" % (row["answer"] or "", analysis or "")

    db.execute(
        "INSERT INTO hint_log(task_id,user_id,question_id,level,content,created_at) VALUES(?,?,?,?,?,?)",
        (tid, uid, qid, str(level), content, int(time.time())))
    db.commit()
    return jsonify({"ok": True, "level": level, "support": HINT_LEVEL[level],
                    "content": content,
                    "label": SUPPORT_LABEL[HINT_LEVEL[level]]})


@app.route("/api/evaluation/me")
def evaluation_me():
    """学生自己看的表现依据：按知识点给出「在何种条件下完成何种表现」。

    规则（对齐学生端 1.7.2）：
      变式中独立正确 → 在变式中能够应用
      本次独立正确   → 本次任务可独立完成
      仅提示下正确   → 提示下能够完成
      只错/看了答案 → 证据尚不足
    """
    uid = int(request.args.get("user_id") or 0)
    db = get_db()
    rows = db.execute(
        "SELECT a.question_id, a.correct, a.support, a.created_at, q.knowledge, q.stem "
        "FROM attempt a JOIN question q ON q.id=a.question_id "
        "WHERE a.user_id=? ORDER BY a.created_at DESC", (uid,)).fetchall()

    groups = {}
    for r in rows:
        kp = (r["knowledge"] or "未标注知识点").split(";")[0]
        g = groups.setdefault(kp, {
            "kp": kp, "total": 0, "independent_right": 0, "hint_right": 0,
            "answer_shown": 0, "wrong": 0, "last": None,
        })
        g["total"] += 1
        g["wrong"] += (1 if r["correct"] == 0 else 0)
        if r["correct"] == 1:
            if r["support"] == "independent":
                g["independent_right"] += 1
            else:
                g["hint_right"] += 1
        if r["support"] == "answer_shown":
            g["answer_shown"] += 1
        if g["last"] is None:
            g["last"] = {"stem": (r["stem"] or "")[:50], "correct": r["correct"],
                         "support": r["support"],
                         "time": time.strftime("%m-%d %H:%M", time.localtime(r["created_at"]))}

    out = []
    for g in groups.values():
        if g["independent_right"] and g["independent_right"] >= 2:
            level = "在变式中能够应用"
        elif g["independent_right"]:
            level = "本次任务可独立完成"
        elif g["hint_right"]:
            level = "提示下能够完成"
        else:
            level = "证据尚不足"
        g["level"] = level
        g["basis"] = ("累计作答 %d 次：独立正确 %d 次、提示下正确 %d 次、看过答案 %d 次、答错 %d 次"
                      % (g["total"], g["independent_right"], g["hint_right"],
                         g["answer_shown"], g["wrong"]))
        out.append(g)

    order = {"在变式中能够应用": 0, "本次任务可独立完成": 1, "提示下能够完成": 2, "证据尚不足": 3}
    out.sort(key=lambda x: (order[x["level"]], -x["total"]))
    return jsonify({"ok": True, "items": out,
                    "note": "单次表现不外推为整章能力；证据不足时会安排补充观察。"})


# ---------------------------------------------------------------- 教师端 · 备课

LESSON_SCHEMA_HINT = """请严格输出 JSON（不要任何解释、不要 markdown 代码围栏），结构如下：
{
  "title": "教学稿标题，如 防火墙教学设计·课堂讨论版",
  "subtitle": "第几章 名称：主题（课时分钟数）",
  "sections": [
    {"key":"goal","title":"一、教学目标","blocks":[
      {"label":"知识目标","text":"…"},{"label":"能力目标","text":"…"},{"label":"素养目标","text":"…"}]},
    {"key":"focus","title":"二、教学重点与难点","blocks":[
      {"label":"重点","text":"…"},{"label":"难点","text":"…"}]},
    {"key":"activity","title":"三、教学活动设计","blocks":[
      {"label":"情境导入（8 分钟）","text":"…"},{"label":"原理精讲（12 分钟）","text":"…"},
      {"label":"分组讨论（10 分钟）","text":"…"},{"label":"案例分析（10 分钟）","text":"…"},
      {"label":"总结提升（5 分钟）","text":"…"}]},
    {"key":"discuss","title":"四、课堂讨论问题","blocks":[{"label":"问题 1","text":"…"}]},
    {"key":"homework","title":"五、课后任务","blocks":[{"label":"任务一","text":"…"}]},
    {"key":"sizheng","title":"六、课程思政融入","blocks":[
      {"label":"案例事实","text":"案例与依据（说明出处或注明公开可核）"},
      {"label":"引导建议","text":"课堂上如何引导，与知识点直接相关"}]}
  ]
}
全部使用简体中文；教学活动各环节的分钟数之和必须等于课时长度。"""


def lesson_extract_json(text):
    """从模型输出里抠出 JSON（容忍前后有多余文字或 ``` 围栏）。"""
    if not text:
        return None
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t)
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        return json.loads(t[i:j + 1])
    except Exception:
        return None


def _lesson_llm(cfg, sys_prompt, user_prompt, max_tokens=2600):
    """非流式的一次性生成（教学稿是结构化产物，不需要逐字吐）。

    模型服务偶发 5xx / 429 会让整次备课或命题前功尽弃，这里做 2 次退避重试；
    其它错误（如 Key 无效）立即抛出，不做无谓等待。
    """
    payload = {
        "model": cfg["model"],
        "messages": [{"role": "system", "content": sys_prompt},
                     {"role": "user", "content": user_prompt}],
        "stream": False, "max_tokens": max_tokens, "temperature": 0.6,
    }
    last = "未知错误"
    for attempt in range(3):
        try:
            r = requests.post(cfg["endpoint"],
                              headers={"Authorization": "Bearer " + cfg["key"],
                                       "Content-Type": "application/json"},
                              json=payload, timeout=180)
        except requests.RequestException as e:
            last = "网络异常：%s" % e
            if attempt == 2:
                break
            time.sleep(2 * (attempt + 1))
            continue
        if r.status_code == 200:
            try:
                return r.json()["choices"][0]["message"]["content"]
            except Exception as e:
                last = "响应解析失败：%s" % e
        else:
            last = "%s 返回 %s" % (cfg["label"], r.status_code)
        if r.status_code not in (429, 500, 502, 503, 504) or attempt == 2:
            break
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(last)


@app.route("/api/lesson/generate", methods=["POST"])
def lesson_generate():
    """生成教学稿（不入库，先作为草稿返回，教师确认后才保存版本）。"""
    cfg = load_llm_cfg()
    if not cfg["key"]:
        return err("服务端未配置 LLM Key", 501)
    d = request.get_json(force=True, silent=True) or {}
    chapter = (d.get("chapter") or "").strip() or "网络安全基础"
    topic = (d.get("topic") or "").strip() or "防火墙技术"
    minutes = int(d.get("minutes") or 45)
    audience = (d.get("audience") or "").strip() or "本科生"
    goal = (d.get("goal") or "").strip()

    hits = search_chunks(chapter + " " + topic, limit=6)
    sources = [{"cid": h["cid"], "asset_id": h["asset_id"], "title": h["title"],
                "page": h["page"], "heading": h["heading"]} for h in hits]
    ref = "\n".join("[c:%d] %s 第%d页：%s" % (h["cid"], h["title"], h["page"], h["snippet"])
                    for h in hits) or "（未检索到直接原文，请依据课程常识组织，并避免编造具体数据）"

    sys_prompt = ("你是《网络空间安全技术》课程的教师教学辅助智能体，擅长把课程内容组织成可直接上课的教学稿。"
                  "不要编造未经核实的数据、法条原文或案例细节；涉及案例时说明依据来源。"
                  "引用课程原文时在句末写 [[c:编号]]，只能用给定的编号。\n" + LESSON_SCHEMA_HINT)
    user_prompt = ("请为以下条件生成教学稿：\n章节：%s\n主题：%s\n课时：%d 分钟\n教学对象：%s\n教师补充要求：%s\n\n"
                   "【课程资料片段】\n%s" % (chapter, topic, minutes, audience, goal or "无", ref))

    raw = _lesson_llm(cfg, sys_prompt, user_prompt)
    data = lesson_extract_json(raw)
    if not data or not data.get("sections"):
        raw2 = _lesson_llm(cfg, sys_prompt + "\n上一次输出不是合法 JSON，请只输出 JSON。", user_prompt)
        data = lesson_extract_json(raw2)
    if not data or not data.get("sections"):
        return err("教学稿生成失败：模型未返回可解析的结构，请重试", 502)

    return jsonify({"ok": True, "lesson": data, "sources": sources,
                    "params": {"chapter": chapter, "topic": topic,
                               "minutes": minutes, "audience": audience, "goal": goal}})


@app.route("/api/lesson/revise", methods=["POST"])
def lesson_revise():
    """按教师的修改意见产出新草稿（覆盖待确认内容，不动已保存版本）。"""
    cfg = load_llm_cfg()
    if not cfg["key"]:
        return err("服务端未配置 LLM Key", 501)
    d = request.get_json(force=True, silent=True) or {}
    lesson = d.get("lesson") or {}
    note = (d.get("note") or "").strip()
    section = (d.get("section") or "").strip()   # 只改某一节时传 key
    if not lesson or not note:
        return err("lesson 与 note 不能为空")

    scope = ("只修改 key 为 %s 的那一节，其余各节原样返回。" % section) if section else "按意见整体调整。"
    sys_prompt = ("你是《网络空间安全技术》课程的教师教学辅助智能体。"
                  "请在保留教师已确认内容的前提下按意见修改教学稿，不编造数据或法条原文。\n" + LESSON_SCHEMA_HINT)
    user_prompt = ("现有教学稿 JSON：\n" + json.dumps(lesson, ensure_ascii=False) +
                   "\n\n教师修改意见：" + note + "\n" + scope +
                   "\n输出修改后的完整 JSON。")

    raw = _lesson_llm(cfg, sys_prompt, user_prompt)
    data = lesson_extract_json(raw)
    if not data or not data.get("sections"):
        return err("修改失败：模型未返回可解析的结构，请换个说法再试", 502)
    return jsonify({"ok": True, "lesson": data})


@app.route("/api/lesson/save", methods=["POST"])
def lesson_save():
    """教师确认后保存：版本号自增，返回保存状态（对应图13「确认并保存」）。"""
    d = request.get_json(force=True, silent=True) or {}
    task_id = int(d.get("task_id") or 0)
    teacher_id = int(d.get("teacher_id") or 0)
    lesson = d.get("lesson") or {}
    sources = d.get("sources") or []
    if not lesson:
        return err("lesson 不能为空")

    db = get_db()
    now = int(time.time())
    if not task_id:
        cur = db.execute(
            "INSERT INTO task(user_id,kind,title,goal,plan,status,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (teacher_id, "edit", lesson.get("title") or "教学稿", "", "{}", "active", now, now))
        task_id = cur.lastrowid

    last = db.execute("SELECT MAX(version) v FROM lesson WHERE task_id=?", (task_id,)).fetchone()
    version = (last["v"] or 0) + 1
    db.execute(
        "INSERT INTO lesson(task_id,teacher_id,version,data,sources,status,created_at) "
        "VALUES(?,?,?,?,?,?,?)",
        (task_id, teacher_id, version, json.dumps(lesson, ensure_ascii=False),
         json.dumps(sources, ensure_ascii=False), "confirmed", now))
    lesson_id = db.execute("SELECT last_insert_rowid() i").fetchone()["i"]
    db.execute("UPDATE task SET status='done', updated_at=? WHERE id=?", (now, task_id))
    _record_reuse(db, d, teacher_id, "lesson", [lesson_id])
    db.commit()
    return jsonify({"ok": True, "task_id": task_id, "version": version,
                    "lesson_id": lesson_id, "saved_at": now, "status": "confirmed",
                    "reuse_linked": bool((d.get("reuse_from") or "").strip())})


@app.route("/api/lesson/list")
def lesson_list():
    tid = int(request.args.get("teacher_id") or 0)
    db = get_db()
    rows = db.execute(
        "SELECT l.id,l.task_id,l.version,l.status,l.created_at,l.data "
        "FROM lesson l WHERE l.teacher_id=? ORDER BY l.created_at DESC LIMIT 10", (tid,)).fetchall()
    out = []
    for r in rows:
        try:
            title = (json.loads(r["data"] or "{}")).get("title") or "教学稿"
        except Exception:
            title = "教学稿"
        out.append({"id": r["id"], "task_id": r["task_id"], "version": r["version"],
                    "status": r["status"], "title": title, "saved_at": r["created_at"]})
    return jsonify({"ok": True, "items": out})


# ---------------------------------------------------------------- 教师端 · 作业与批阅

def _seed_class(db):
    """演示用班级：2301 班，教师=陈海，学生=林小舟。"""
    row = db.execute("SELECT id FROM class WHERE name='网络空间安全 2301 班'").fetchone()
    if row:
        return row["id"]
    tid = db.execute("SELECT id FROM user WHERE role='teacher' ORDER BY id LIMIT 1").fetchone()
    sid = db.execute("SELECT id FROM user WHERE role='student' ORDER BY id LIMIT 1").fetchone()
    now = int(time.time())
    cur = db.execute("INSERT INTO class(name,term,teacher_id,created_at) VALUES(?,?,?,?)",
                     ("网络空间安全 2301 班", "2026-2027-1", tid["id"] if tid else 0, now))
    cid = cur.lastrowid
    if sid:
        db.execute("INSERT OR IGNORE INTO enrollment(class_id,user_id,joined_at) VALUES(?,?,?)",
                   (cid, sid["id"], now))
    db.commit()
    return cid


DEMO_ROSTER_NAMES = [
    "王雨桐", "李思远", "张若曦", "刘子涵", "陈嘉禾", "杨博文", "赵一鸣", "黄予安",
    "周衍", "吴桐雨", "徐嘉行", "孙以宁", "马逸凡", "朱语晨", "胡明远", "郭子谦",
    "何知远", "高雅琪", "林澈", "罗思嘉", "梁辰", "宋亦舟", "唐若川", "许可欣",
]


def _seed_demo_roster(db):
    """演示班级 2302 班：24 名学生 + 3 份已发布作业 + 作答与批阅记录 + 学生提问。

    只种一次（meta 标记），且题库为空时跳过 —— 目的是让「查看班级学情」「批阅作业」
    打开就有真实分布可讲，而不是空表。数据全部落在 class 2302，不影响 2301 的回归测试。
    """
    if db.execute("SELECT v FROM meta WHERE k='demo_roster_v1'").fetchone():
        return
    if db.execute("SELECT COUNT(*) c FROM question").fetchone()["c"] < 10:
        return                      # 题库还没导入，等下次启动再种
    tid = db.execute("SELECT id FROM user WHERE role='teacher' ORDER BY id LIMIT 1").fetchone()
    if not tid:
        return
    tid = tid["id"]
    now = int(time.time())
    cur = db.execute("INSERT INTO class(name,term,teacher_id,created_at) VALUES(?,?,?,?)",
                     ("网络空间安全 2302 班", "2026-2027-1", tid, now))
    cid = cur.lastrowid
    pwd = bcrypt.hashpw("Zhian2026".encode(), bcrypt.gensalt()).decode()
    sids = []
    for i, name in enumerate(DEMO_ROSTER_NAMES):
        r = db.execute("SELECT id FROM user WHERE name=?", (name,)).fetchone()
        if r:
            sid = r["id"]
        else:
            sid = db.execute(
                "INSERT INTO user(name,role,status,email,phone,password_hash,created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (name, "student", "active", "demo%02d@zhian.edu.cn" % (i + 1), None,
                 pwd, now)).lastrowid
        db.execute("INSERT OR IGNORE INTO enrollment(class_id,user_id,joined_at) VALUES(?,?,?)",
                   (cid, sid, now))
        sids.append(sid)

    plans = [("第6章 应用安全基础 · 课堂作业", "应用安全", 5),
             ("第3章 网络安全基础 · 随堂测", "网络安全", 5),
             ("第2章 密码学基础 · 概念巩固", "密码学", 4)]
    qrows = db.execute(
        "SELECT id,qtype,stem,options,answer,analysis,difficulty,knowledge FROM question "
        "WHERE status='published' AND qtype IN ('单选题','判断题') ORDER BY id LIMIT 60").fetchall()
    if len(qrows) < 12:
        db.rollback()
        return
    rnd = random.Random(20261107)          # 固定种子：每次重建的分布一致
    asks_pool = [
        "状态检测防火墙为什么能识别已经建立的连接？课上讲的会话表我没想明白。",
        "HTTPS 已经在传输入口加密了，为什么还要做完整性校验？两者不是一回事吗？",
        "同源策略到底限制了什么？为什么 CSRF 能绕过它？",
        "数字签名和消息认证码都能防篡改，实际项目里怎么选？",
        "缓冲区溢出那道题，为什么返回地址覆盖要精确到 4 字节？",
        "Redis 未授权访问的加固，只有 bind 和内网两条路吗？",
    ]
    for i, (title, kw, n) in enumerate(plans):
        picked = [q for q in qrows if kw in (q["knowledge"] or "")][:n] or list(qrows[i * n:(i + 1) * n])
        items = [{"id": q["id"], "qtype": q["qtype"], "stem": q["stem"],
                  "options": json.loads(q["options"] or "[]"), "answer": q["answer"],
                  "analysis": q["analysis"] or "", "difficulty": q["difficulty"],
                  "knowledge": q["knowledge"] or ""} for q in picked]
        aid = db.execute(
            "INSERT INTO assignment(title,class_id,teacher_id,due_at,open_answer,hint_rule,"
            "snapshot,status,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (title, cid, tid, now + (14 - i * 4) * 86400, 1 if i == 0 else 0, "idea",
             json.dumps(items, ensure_ascii=False), "published", now - (10 - i * 3) * 86400)).lastrowid
        for k, sid in enumerate(sids):
            ability = 0.52 + (k % 10) * 0.045 + (0.03 if i == 0 else 0)
            if (k + i) % 7 == 0 and i > 0:
                continue                   # 少量缺席：留给「提交不足」预警
            if k % 8 == 3 and i == 2:
                continue                   # 个别学生只交了前两份，形成参与度差异
            pending = (k % 6 == 0)         # 约 1/6 的提交还没批阅，供批阅页使用
            for q in items:
                right = 1 if rnd.random() < ability else 0
                support = "hint_general" if rnd.random() < 0.16 else "independent"
                db.execute(
                    "INSERT INTO attempt(assignment_id,task_id,user_id,question_id,answer,correct,"
                    "support,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (aid, 0, sid, q["id"], q["answer"] if right else "B", right, support,
                     now - (9 - i) * 86400))
                draft = ("本次作答正确。可让学生在变式中再验证一次。" if right
                         else "本次作答有误，建议对照解析中的关键条件重讲一次。")
                db.execute(
                    "INSERT INTO feedback(assignment_id,student_id,question_id,correct,comment,"
                    "ai_draft,published_at,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (aid, sid, q["id"], right,
                     "" if pending else "已核对：%s" % ("思路正确，注意边界条件。" if right
                                                       else "再对照「" + (q["knowledge"] or "相关知识点") + "」复习一遍。"),
                     draft, 0 if pending else now - (8 - i) * 86400, now - (9 - i) * 86400))
    for j, text in enumerate(asks_pool):
        sid = sids[j * 3 % len(sids)]
        replied = j >= 3
        db.execute(
            "INSERT INTO ask_teacher(user_id,class_id,question,context,reply,replied_at,replied_by,"
            "created_at) VALUES(?,?,?,?,?,?,?,?)",
            (sid, cid, text, "来自「学习辅导」对话",
             "这个问题问得好，下节课我用一张图再讲一次，你也可以先看第 3 章相关页。" if replied else "",
             now - 3600 if replied else 0, tid if replied else 0, now - (j + 2) * 7200))
    db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('demo_roster_v1',?)", (str(now),))
    db.commit()


@app.route("/api/class/list")
def class_list():
    db = get_db()
    _seed_class(db)
    rows = db.execute(
        "SELECT c.id,c.name,c.term,(SELECT COUNT(*) FROM enrollment e WHERE e.class_id=c.id) n "
        "FROM class c ORDER BY c.id").fetchall()
    return jsonify({"ok": True, "items": [dict(r) for r in rows]})


@app.route("/api/class/search")
def class_search():
    """按老师姓名（或班级名）查班级，供学生注册/登录时选班。"""
    kw = (request.args.get("teacher") or "").strip()
    db = get_db()
    if not kw:
        return jsonify({"ok": True, "items": [], "note": "请先输入任课老师姓名"})
    like = "%" + kw + "%"
    rows = db.execute(
        "SELECT c.id,c.name,c.term,u.name teacher_name,"
        "(SELECT COUNT(*) FROM enrollment e WHERE e.class_id=c.id) students "
        "FROM class c JOIN user u ON u.id=c.teacher_id AND u.role='teacher' "
        "WHERE u.name LIKE ? OR c.name LIKE ? ORDER BY u.name, c.id", (like, like)).fetchall()
    items = [dict(r) for r in rows]
    return jsonify({"ok": True, "items": items,
                    "note": "" if items else "没有找到这位老师名下的班级，请核对姓名或联系老师"})


@app.route("/api/class/mine")
def class_mine():
    """当前账号的班级归属：学生返回 class，教师返回名下 classes。"""
    uid = int(request.args.get("user_id") or 0)
    db = get_db()
    row = db.execute("SELECT role FROM user WHERE id=?", (uid,)).fetchone()
    if not row:
        return err("用户不存在", 404)
    if row["role"] == "teacher":
        return jsonify({"ok": True, "classes": teacher_classes(db, uid)})
    return jsonify({"ok": True, "class": user_class(db, uid)})


@app.route("/api/class/join", methods=["POST"])
def class_join():
    """学生选定班级：一个学生只保留一个班级归属，换班时旧的自动移出。"""
    d = request.get_json(force=True, silent=True) or {}
    uid = int(d.get("user_id") or 0)
    cid = int(d.get("class_id") or 0)
    if not uid or not cid:
        return err("参数不完整")
    db = get_db()
    row = db.execute("SELECT id,name FROM class WHERE id=?", (cid,)).fetchone()
    if not row:
        return err("班级不存在", 404)
    now = int(time.time())
    db.execute("DELETE FROM enrollment WHERE user_id=? AND class_id<>?", (uid, cid))
    db.execute("INSERT OR IGNORE INTO enrollment(class_id,user_id,joined_at) VALUES(?,?,?)",
               (cid, uid, now))
    db.commit()
    return jsonify({"ok": True, "class": user_class(db, uid)})


# ---------------------------------------------------------------- 教师端 · 班级学情

def _class_roster(db, cid):
    return db.execute(
        "SELECT u.id,u.name FROM enrollment e JOIN user u ON u.id=e.user_id "
        "WHERE e.class_id=? ORDER BY u.id", (cid,)).fetchall()


@app.route("/api/class/analytics")
def class_analytics():
    """班级学情：为「查看班级学情」提供可讲清的数据（不生成新数据，只做统计）。

    口径写在返回值里，教师端据此向学生解释：
      · 正确率 = 已判定客观题的答对数 / 已判定题数（主观题不计入）
      · 提交率 = 已提交的「学生×作业」组合 / (班级人数 × 作业份数)
      · 提示依赖 = 使用过提示的作答数 / 已作答数
      · 需关注 = 正确率 < 60%，或提示依赖 >= 50%，或提交率 < 50%
    """
    db = get_db()
    classes = [dict(r) for r in db.execute(
        "SELECT c.id,c.name,c.term,(SELECT COUNT(*) FROM enrollment e WHERE e.class_id=c.id) n "
        "FROM class c ORDER BY c.id").fetchall()]
    cid = int(request.args.get("class_id") or 0)
    if not cid:
        cid = max(classes, key=lambda c: c["n"])["id"] if classes else 0
    cur = [c for c in classes if c["id"] == cid]
    if not cur:
        return jsonify({"ok": True, "classes": classes, "class": None})
    info = cur[0]

    roster = _class_roster(db, cid)
    assigns = db.execute(
        "SELECT id,title,snapshot,status FROM assignment WHERE class_id=? ORDER BY id",
        (cid,)).fetchall()
    snap_knowledge = {}
    for a in assigns:
        try:
            items = json.loads(a["snapshot"] or "[]")
        except Exception:
            items = []
        for it in items:
            snap_knowledge[(a["id"], it.get("id"))] = (it.get("knowledge") or "").strip()

    rows = db.execute(
        "SELECT f.assignment_id,f.student_id,f.question_id,f.correct,f.published_at,"
        " x.support,x.answer "
        "FROM feedback f JOIN assignment a ON a.id=f.assignment_id "
        "LEFT JOIN attempt x ON x.assignment_id=f.assignment_id "
        "  AND x.user_id=f.student_id AND x.question_id=f.question_id "
        "WHERE a.class_id=?", (cid,)).fetchall()

    per = {}
    for u in roster:
        per[u["id"]] = {"id": u["id"], "name": u["name"], "answered": 0, "right": 0,
                        "wrong": 0, "hint": 0, "pending": 0, "assigns": set()}
    kp = {}
    for r in rows:
        s = per.get(r["student_id"])
        if not s:
            continue
        s["assigns"].add(r["assignment_id"])
        if r["correct"] is not None:
            s["answered"] += 1
            if r["correct"] == 1:
                s["right"] += 1
            else:
                s["wrong"] += 1
            raw = snap_knowledge.get((r["assignment_id"], r["question_id"]), "")
            for name in re.split(r"[;；,，/、]", raw):
                name = name.strip()
                if not name:
                    continue
                d = kp.setdefault(name, {"name": name, "answered": 0, "wrong": 0})
                d["answered"] += 1
                if r["correct"] == 0:
                    d["wrong"] += 1
        if not r["published_at"]:
            s["pending"] += 1
        if r["support"] and r["support"] != "independent":
            s["hint"] += 1

    total_ans = total_right = 0
    bands = [{"name": "优秀", "hint": "≥85%", "n": 0},
             {"name": "良好", "hint": "70–85%", "n": 0},
             {"name": "及格", "hint": "60–70%", "n": 0},
             {"name": "待提升", "hint": "<60%", "n": 0},
             {"name": "暂无作答", "hint": "—", "n": 0}]
    students = []
    for s in per.values():
        n_assign = len(assigns) or 1
        rate = (round(s["right"] * 100.0 / s["answered"]) if s["answered"] else None)
        sub_rate = round(len(s["assigns"]) * 100.0 / n_assign)
        hint_rate = round(s["hint"] * 100.0 / s["answered"]) if s["answered"] else 0
        total_ans += s["answered"]
        total_right += s["right"]
        if rate is None:
            b = 4
        elif rate >= 85:
            b = 0
        elif rate >= 70:
            b = 1
        elif rate >= 60:
            b = 2
        else:
            b = 3
        bands[b]["n"] += 1
        flags = []
        if rate is not None and rate < 60:
            flags.append("正确率偏低")
        if hint_rate >= 50 and s["answered"]:
            flags.append("提示依赖高")
        if sub_rate < 50:
            flags.append("提交不足")
        students.append({
            "id": s["id"], "name": s["name"], "answered": s["answered"],
            "right": s["right"], "rate": rate, "submit_rate": sub_rate,
            "hint_rate": hint_rate, "pending": s["pending"],
            "band": bands[b]["name"], "flags": flags, "need": bool(flags)
        })
    # 需要关注的学生排前面，其余按正确率升序（薄弱的先看到）
    students.sort(key=lambda x: (-len(x["flags"]), x["rate"] if x["rate"] is not None else 999, x["name"]))

    weak = []
    for d in kp.values():
        if d["answered"] < 2:
            continue
        weak.append({"name": d["name"], "answered": d["answered"], "wrong": d["wrong"],
                     "error_rate": round(d["wrong"] * 100.0 / d["answered"])})
    weak.sort(key=lambda x: (-x["error_rate"], -x["wrong"]))
    weak = weak[:6]

    submitted_pairs = sum(len(s["assigns"]) for s in per.values())
    return jsonify({
        "ok": True, "classes": classes,
        "class": {"id": cid, "name": info["name"], "term": info["term"],
                  "students": len(roster), "assignments": len(assigns)},
        "kpi": {
            "students": len(roster),
            "assignments": len(assigns),
            "avg_rate": (round(total_right * 100.0 / total_ans) if total_ans else None),
            "submit_rate": (round(submitted_pairs * 100.0 / (len(roster) * len(assigns)))
                            if roster and assigns else 0),
            "need": len([s for s in students if s["need"]]),
            "answered": total_ans
        },
        "bands": bands, "students": students, "weak": weak,
        "note": "统计口径：正确率只计已判定客观题；提示依赖统计使用过提示的作答；"
                "需关注 = 正确率<60% 或 提示依赖≥50% 或 提交率<50%"
    })


# ---------------------------------------------------------------- 学生提问 → 教师答疑

@app.route("/api/ask/create", methods=["POST"])
def ask_create():
    """学生把没解决的问题转给老师：只登记问题，不改动对话内容。"""
    d = request.get_json(force=True, silent=True) or {}
    uid = int(d.get("user_id") or 0)
    question = (d.get("question") or "").strip()
    if not uid or not question:
        return err("参数不完整")
    db = get_db()
    row = db.execute("SELECT class_id FROM enrollment WHERE user_id=? ORDER BY class_id LIMIT 1",
                     (uid,)).fetchone()
    cid = row["class_id"] if row else 0
    cur = db.execute(
        "INSERT INTO ask_teacher(user_id,class_id,question,context,created_at) VALUES(?,?,?,?,?)",
        (uid, cid, question[:600], (d.get("context") or "")[:600], int(time.time())))
    db.commit()
    return jsonify({"ok": True, "id": cur.lastrowid, "class_id": cid})


@app.route("/api/ask/mine")
def ask_mine():
    """学生：我提过的问题与老师的回复（有回复的排前面）。"""
    uid = int(request.args.get("user_id") or 0)
    db = get_db()
    rows = db.execute(
        "SELECT a.id,a.question,a.context,a.reply,a.replied_at,a.created_at,u.name teacher "
        "FROM ask_teacher a LEFT JOIN user u ON u.id=a.replied_by "
        "WHERE a.user_id=? ORDER BY (a.replied_at>0) DESC, a.created_at DESC LIMIT 30",
        (uid,)).fetchall()
    return jsonify({"ok": True, "items": [dict(r) for r in rows]})


@app.route("/api/ask/inbox")
def ask_inbox():
    """教师：本班学生提问，未回复的排前面。"""
    tid = int(request.args.get("teacher_id") or 0)
    db = get_db()
    rows = db.execute(
        "SELECT a.id,a.user_id,a.class_id,a.question,a.context,a.reply,a.replied_at,a.created_at,"
        " u.name student, c.name class_name "
        "FROM ask_teacher a JOIN user u ON u.id=a.user_id "
        "LEFT JOIN class c ON c.id=a.class_id "
        "JOIN class tc ON tc.id=a.class_id AND tc.teacher_id=? "
        "ORDER BY (a.replied_at>0), a.created_at DESC LIMIT 40", (tid,)).fetchall()
    items = [dict(r) for r in rows]
    return jsonify({"ok": True, "items": items,
                    "pending": len([x for x in items if not x["replied_at"]])})


@app.route("/api/ask/<int:aid>", methods=["DELETE"])
def ask_delete(aid):
    """学生撤回自己还没被回复的提问；已回复的保留作为答疑记录。"""
    uid = int(request.args.get("user_id") or 0)
    db = get_db()
    row = db.execute("SELECT user_id,replied_at FROM ask_teacher WHERE id=?", (aid,)).fetchone()
    if not row:
        return err("提问不存在", 404)
    if uid and row["user_id"] != uid:
        return err("只能撤回自己的提问", 403)
    if row["replied_at"]:
        return err("老师已回复，不能撤回", 409)
    db.execute("DELETE FROM ask_teacher WHERE id=?", (aid,))
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/ask/reply", methods=["POST"])
def ask_reply():
    d = request.get_json(force=True, silent=True) or {}
    aid = int(d.get("id") or 0)
    tid = int(d.get("teacher_id") or 0)
    reply = (d.get("reply") or "").strip()
    if not aid or not reply:
        return err("回复内容不能为空")
    db = get_db()
    row = db.execute("SELECT id FROM ask_teacher WHERE id=?", (aid,)).fetchone()
    if not row:
        return err("提问不存在", 404)
    db.execute("UPDATE ask_teacher SET reply=?,replied_at=?,replied_by=? WHERE id=?",
               (reply[:1000], int(time.time()), tid, aid))
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/dashboard")
def dashboard():
    """首页待办计数：学生=未完成练习/老师回复；教师=待批阅/待回复提问。"""
    db = get_db()
    uid = int(request.args.get("user_id") or 0)
    role = (request.args.get("role") or "student").strip()
    if role == "teacher":
        pending_review = db.execute(
            "SELECT COUNT(DISTINCT f.student_id||'-'||f.assignment_id) c FROM feedback f "
            "JOIN assignment a ON a.id=f.assignment_id "
            "WHERE a.teacher_id=? AND f.published_at=0", (uid,)).fetchone()["c"]
        asks = db.execute(
            "SELECT COUNT(*) c FROM ask_teacher a JOIN class c ON c.id=a.class_id "
            "WHERE c.teacher_id=? AND a.replied_at=0", (uid,)).fetchone()["c"]
        return jsonify({"ok": True, "role": "teacher",
                        "pending_review": pending_review, "pending_asks": asks})
    todo = db.execute(
        "SELECT COUNT(*) c FROM assignment a JOIN enrollment e ON e.class_id=a.class_id AND e.user_id=? "
        "WHERE a.status='published' AND NOT EXISTS(SELECT 1 FROM feedback f "
        " WHERE f.assignment_id=a.id AND f.student_id=?)", (uid, uid)).fetchone()["c"]
    replied = db.execute(
        "SELECT COUNT(*) c FROM ask_teacher WHERE user_id=? AND replied_at>0", (uid,)).fetchone()["c"]
    return jsonify({"ok": True, "role": "student",
                    "todo_assignments": todo, "replied_asks": replied})


@app.route("/api/assignment/prepare", methods=["POST"])
def assignment_prepare():
    """按条件选题并生成发布摘要（不发布，等教师确认）。"""
    d = request.get_json(force=True, silent=True) or {}
    count = min(max(int(d.get("count") or 3), 1), 10)
    chapter = (d.get("chapter") or "").strip()
    knowledge = (d.get("knowledge") or "").strip()
    difficulty = (d.get("difficulty") or "").strip()

    db = get_db()
    base = ("SELECT id,qtype,stem,options,answer,analysis,difficulty,knowledge FROM question "
            "WHERE status='published' AND qtype IN ('单选题','判断题')")
    rows, note = [], ""
    # 题库的 chapter 字段大量为空，章节筛不出来时逐级放宽，并在摘要里如实说明
    attempts = [
        (base + " AND chapter=? AND knowledge LIKE ? ORDER BY RANDOM() LIMIT ?", [chapter, "%" + knowledge + "%", count]),
        (base + " AND knowledge LIKE ? ORDER BY RANDOM() LIMIT ?", ["%" + knowledge + "%", count]),
        (base + " AND difficulty=? ORDER BY RANDOM() LIMIT ?", [difficulty, count]),
        (base + " ORDER BY RANDOM() LIMIT ?", [count]),
    ]
    for sql, args in attempts:
        if not sql.count("?") == len(args):
            continue
        if "chapter=?" in sql and not chapter:
            continue
        if "knowledge LIKE ?" in sql and not knowledge:
            continue
        if "difficulty=?" in sql and not difficulty:
            continue
        rows = db.execute(sql, args).fetchall()
        if rows:
            if sql is not attempts[0][0] and (chapter or knowledge):
                note = "题库中该章节/知识点的标签覆盖不全，已放宽条件选取，请核对题目是否匹配你的作业目标。"
            break
    if not rows:
        return err("没有符合条件的题目，换个范围试试")
    items = [{"id": r["id"], "qtype": r["qtype"], "stem": r["stem"],
              "options": json.loads(r["options"] or "[]"),
              "answer": r["answer"], "analysis": r["analysis"] or "",
              "difficulty": r["difficulty"], "knowledge": r["knowledge"] or ""} for r in rows]
    dist = {}
    for it in items:
        dist[it["difficulty"] or "未标注"] = dist.get(it["difficulty"] or "未标注", 0) + 1
    return jsonify({"ok": True, "items": items, "count": len(items), "dist": dist,
                    "note": note})


@app.route("/api/assignment/publish", methods=["POST"])
def assignment_publish():
    """发布：把题目副本冻结成快照，之后改题库不影响进行中的作业。"""
    d = request.get_json(force=True, silent=True) or {}
    title = (d.get("title") or "").strip() or "课程作业"
    items = d.get("items") or []
    teacher_id = int(d.get("teacher_id") or 0)
    if not items:
        return err("没有可发布的题目")
    db = get_db()
    class_id = int(d.get("class_id") or 0) or _seed_class(db)
    due_days = int(d.get("due_days") or 7)
    now = int(time.time())
    snapshot = json.dumps(items, ensure_ascii=False)
    cur = db.execute(
        "INSERT INTO assignment(title,class_id,teacher_id,due_at,open_answer,hint_rule,snapshot,status,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (title, class_id, teacher_id, now + due_days * 86400,
         1 if d.get("open_answer") else 0,
         d.get("hint_rule") or "idea", snapshot, "published", now))
    aid = cur.lastrowid
    _record_reuse(db, d, teacher_id, "assignment", [aid])
    db.commit()
    return jsonify({"ok": True, "assignment_id": aid, "class_id": class_id,
                    "due_at": now + due_days * 86400, "count": len(items),
                    "reuse_linked": bool((d.get("reuse_from") or "").strip())})


@app.route("/api/assignment/teacher")
def assignment_teacher():
    tid = int(request.args.get("teacher_id") or 0)
    db = get_db()
    rows = db.execute(
        "SELECT a.id,a.title,a.class_id,a.due_at,a.open_answer,a.status,a.created_at,a.snapshot,"
        " c.name class_name,"
        " (SELECT COUNT(*) FROM enrollment e WHERE e.class_id=a.class_id) assigned,"
        " (SELECT COUNT(DISTINCT f.student_id) FROM feedback f WHERE f.assignment_id=a.id) submitted,"
        " (SELECT COUNT(DISTINCT f.student_id) FROM feedback f WHERE f.assignment_id=a.id"
        "   AND f.published_at=0) pending"
        " FROM assignment a LEFT JOIN class c ON c.id=a.class_id"
        " WHERE a.teacher_id=? ORDER BY a.id DESC LIMIT 20", (tid,)).fetchall()
    out = []
    for r in rows:
        try:
            n = len(json.loads(r["snapshot"] or "[]"))
        except Exception:
            n = 0
        out.append({"id": r["id"], "title": r["title"], "class_name": r["class_name"],
                    "due_at": r["due_at"], "open_answer": r["open_answer"], "status": r["status"],
                    "questions": n, "assigned": r["assigned"], "submitted": r["submitted"],
                    "pending": r["pending"]})
    return jsonify({"ok": True, "items": out})


@app.route("/api/assignment/for-me")
def assignment_for_me():
    """学生：本班已发布的作业 + 我是否已提交。答案是否可见由 open_answer 控制。"""
    uid = int(request.args.get("user_id") or 0)
    db = get_db()
    rows = db.execute(
        "SELECT a.id,a.title,a.due_at,a.open_answer,a.snapshot,c.name class_name,"
        " (SELECT COUNT(*) FROM feedback f WHERE f.assignment_id=a.id AND f.student_id=?) mine,"
        " (SELECT MAX(f.published_at) FROM feedback f WHERE f.assignment_id=a.id AND f.student_id=?) pub"
        " FROM assignment a"
        " JOIN enrollment e ON e.class_id=a.class_id AND e.user_id=?"
        " LEFT JOIN class c ON c.id=a.class_id"
        " WHERE a.status='published' ORDER BY a.id DESC LIMIT 20", (uid, uid, uid)).fetchall()
    out = []
    for r in rows:
        try:
            n = len(json.loads(r["snapshot"] or "[]"))
        except Exception:
            n = 0
        out.append({"id": r["id"], "title": r["title"], "due_at": r["due_at"],
                    "class_name": r["class_name"], "questions": n,
                    "open_answer": bool(r["open_answer"]),
                    "submitted": r["mine"] > 0, "feedback_published": (r["pub"] or 0) > 0})
    return jsonify({"ok": True, "items": out})


@app.route("/api/assignment/<int:aid>")
def assignment_detail(aid):
    """取作业题目（从快照读，不读题库）+ 我的作答与反馈。"""
    uid = int(request.args.get("user_id") or 0)
    db = get_db()
    a = db.execute("SELECT * FROM assignment WHERE id=?", (aid,)).fetchone()
    if not a:
        return err("作业不存在", 404)
    items = json.loads(a["snapshot"] or "[]")
    mine = db.execute(
        "SELECT question_id,answer,correct,support FROM attempt "
        "WHERE assignment_id=? AND user_id=?", (aid, uid)).fetchall() if uid else []
    mymap = {m["question_id"]: dict(m) for m in mine}
    fb = db.execute(
        "SELECT question_id,correct,comment,ai_draft,published_at FROM feedback "
        "WHERE assignment_id=? AND student_id=?", (aid, uid)).fetchall() if uid else []
    fbmap = {}
    for f in fb:
        if f["published_at"]:
            fbmap[f["question_id"]] = dict(f)

    released = bool(a["open_answer"])
    out_items = []
    for it in items:
        q = {"id": it["id"], "qtype": it["qtype"], "stem": it["stem"],
             "options": it.get("options") or [], "difficulty": it.get("difficulty"),
             "knowledge": it.get("knowledge") or ""}
        m = mymap.get(it["id"])
        if m:
            q["my_answer"] = m["answer"]
        f = fbmap.get(it["id"])
        if f:
            q["comment"] = f["comment"]
            q["correct"] = f["correct"]
        # 答案与解析只在教师开放后下发（服务端控制）
        if released:
            q["answer"] = it.get("answer")
            q["answer_key"] = answer_key(it.get("answer"), it.get("options"))
            q["analysis"] = it.get("analysis")
        out_items.append(q)
    return jsonify({"ok": True, "assignment": {
        "id": a["id"], "title": a["title"], "due_at": a["due_at"],
        "open_answer": released, "hint_rule": a["hint_rule"],
    }, "items": out_items})


@app.route("/api/assignment/submit", methods=["POST"])
def assignment_submit():
    """学生提交作业：落 attempt + feedback 草稿（AI 只给草稿，教师确认后才发布）。"""
    d = request.get_json(force=True, silent=True) or {}
    aid = int(d.get("assignment_id") or 0)
    uid = int(d.get("user_id") or 0)
    answers = d.get("answers") or {}
    supports = d.get("supports") or {}
    if not aid or not answers:
        return err("参数不完整")

    db = get_db()
    a = db.execute("SELECT * FROM assignment WHERE id=?", (aid,)).fetchone()
    if not a:
        return err("作业不存在", 404)
    items = json.loads(a["snapshot"] or "[]")
    by_id = {it["id"]: it for it in items}
    now = int(time.time())
    right = total = 0
    results = []
    for qid_s, val in answers.items():
        qid = int(qid_s)
        it = by_id.get(qid)
        if not it:
            continue
        your = str(val or "").strip().upper()
        std = answer_key(it.get("answer"), it.get("options"))
        objective = it.get("qtype") in ("单选题", "判断题") and bool(std)
        is_right = (1 if your == std else 0) if objective else None
        if objective:
            total += 1
            right += is_right
        db.execute(
            "INSERT INTO attempt(assignment_id,task_id,user_id,question_id,answer,correct,support,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (aid, 0, uid, qid, your, is_right, supports.get(str(qid)) or "independent", now))
        # AI 评价草稿：客观题给判定，主观题提示需教师复核
        draft = ("本次作答正确。可让学生在变式中再验证一次。" if is_right == 1 else
                 "本次作答有误，建议对照解析中的关键条件重讲一次。" if is_right == 0 else
                 "主观题，需教师依据评价要点复核。")
        db.execute(
            "INSERT INTO feedback(assignment_id,student_id,question_id,correct,comment,ai_draft,published_at,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (aid, uid, qid, is_right, "", draft, 0, now))
        results.append({"id": qid, "your": your, "objective": objective, "is_right": is_right})
    db.commit()
    return jsonify({"ok": True, "summary": {"total": total, "right": right}, "results": results,
                    "open_answer": bool(a["open_answer"])})


@app.route("/api/assignment/<int:aid>/submissions")
def assignment_submissions(aid):
    """教师批阅：按学生列出作答、支持条件与 AI 草稿。"""
    db = get_db()
    a = db.execute("SELECT * FROM assignment WHERE id=?", (aid,)).fetchone()
    if not a:
        return err("作业不存在", 404)
    items = {it["id"]: it for it in json.loads(a["snapshot"] or "[]")}
    rows = db.execute(
        "SELECT f.id,f.student_id,u.name,f.question_id,f.correct,f.comment,f.ai_draft,f.published_at,"
        " x.answer,x.support,x.created_at"
        " FROM feedback f JOIN user u ON u.id=f.student_id"
        " LEFT JOIN attempt x ON x.assignment_id=f.assignment_id AND x.user_id=f.student_id"
        "   AND x.question_id=f.question_id"
        " WHERE f.assignment_id=? ORDER BY f.student_id, f.question_id", (aid,)).fetchall()
    students = {}
    for r in rows:
        s = students.setdefault(r["student_id"], {
            "student_id": r["student_id"], "name": r["name"], "items": [], "published": True})
        it = items.get(r["question_id"], {})
        if not r["published_at"]:
            s["published"] = False
        s["items"].append({
            "feedback_id": r["id"], "question_id": r["question_id"],
            "stem": it.get("stem") or "", "qtype": it.get("qtype"),
            "options": it.get("options") or [], "knowledge": it.get("knowledge") or "",
            "correct": r["correct"], "my_answer": r["answer"], "support": r["support"],
            # 教师批阅必须看得到标准答案，否则判断不了学生错在哪一步
            "std_answer": it.get("answer") or "",
            "std_key": answer_key(it.get("answer"), it.get("options")),
            "ai_draft": r["ai_draft"], "comment": r["comment"], "published": bool(r["published_at"]),
        })
    return jsonify({"ok": True, "assignment": {"id": a["id"], "title": a["title"],
                                               "open_answer": a["open_answer"]},
                    "students": list(students.values())})


@app.route("/api/assignment/feedback/publish", methods=["POST"])
def assignment_feedback_publish():
    """教师确认后发布反馈（可逐题改评语、改判定）。"""
    d = request.get_json(force=True, silent=True) or {}
    aid = int(d.get("assignment_id") or 0)
    sid = int(d.get("student_id") or 0)
    items = d.get("items") or []
    if not aid or not sid:
        return err("参数不完整")
    db = get_db()
    now = int(time.time())
    for it in items:
        fid = it.get("feedback_id")
        if not fid:
            continue
        sets = ["comment=?", "published_at=?"]
        args = [it.get("comment") or "", now]
        if it.get("correct") in (0, 1, None):
            sets.append("correct=?")
            args.append(it.get("correct"))
        args += [fid]
        db.execute("UPDATE feedback SET " + ",".join(sets) + " WHERE id=?", args)
    db.commit()
    return jsonify({"ok": True, "published_at": now})


# ---------------------------------------------------------------- 教师端 · 命题编审

QUESTION_SCHEMA_HINT = """请严格输出 JSON（不要解释、不要 markdown 围栏）：
{
  "questions": [
    {
      "qtype": "单选题 | 判断题 | 简答题 | 情境分析题",
      "stem": "题干（表述准确、条件充分，不使用「以上都对」这类无效选项）",
      "options": [{"key":"A","text":"…"},{"key":"B","text":"…"},{"key":"C","text":"…"},{"key":"D","text":"…"}],
      "answer": "单选题填选项字母（如 C）；判断题填 对/错；主观题填参考要点（分号分隔）",
      "analysis": "解析：必须说明关键理由，而不只是重复答案",
      "hint": "一般思路提示（不泄露答案），控制在 40 字内",
      "knowledge": "知识点，与课程题库口径一致（如 网络安全;密码学）",
      "difficulty": "易 | 中 | 难",
      "cognitive": "记忆 | 理解 | 应用 | 分析"
    }
  ]
}
判断题的 options 固定输出 [{"key":"A","text":"对"},{"key":"B","text":"错"}]。主观题 options 输出 []。"""


def _stem_norm(s):
    return re.sub(r"[\s，。；：、（）()【】\[\]“”\"'？?!.]", "", s or "")


def find_similar(stem, db, limit=3, threshold=0.72):
    """与题库做相似性检查：只提示，是否保留由教师决定。"""
    from difflib import SequenceMatcher
    t = _stem_norm(stem)
    if len(t) < 6:
        return []
    out = []
    for r in db.execute("SELECT id,stem,knowledge FROM question").fetchall():
        s = _stem_norm(r["stem"])
        if not s:
            continue
        ratio = SequenceMatcher(None, t, s).ratio()
        if ratio >= threshold:
            out.append({"id": r["id"], "stem": (r["stem"] or "")[:60],
                        "knowledge": r["knowledge"] or "", "ratio": round(ratio, 2)})
    out.sort(key=lambda x: -x["ratio"])
    return out[:limit]


@app.route("/api/question/generate", methods=["POST"])
def question_generate():
    """按命题条件生成题目草稿（不入库，先进编审工作区）。"""
    cfg = load_llm_cfg()
    if not cfg["key"]:
        return err("服务端未配置 LLM Key", 501)
    d = request.get_json(force=True, silent=True) or {}
    chapter = (d.get("chapter") or "").strip()
    knowledge = (d.get("knowledge") or "").strip()
    qtype = (d.get("qtype") or "单选题").strip()
    difficulty = (d.get("difficulty") or "中").strip()
    count = min(max(int(d.get("count") or 3), 1), 8)
    cognitive = (d.get("cognitive") or "").strip()
    audience = (d.get("audience") or "本科生").strip()

    hits = search_chunks((chapter + " " + knowledge).strip() or "网络安全", limit=5)
    sources = [{"cid": h["cid"], "asset_id": h["asset_id"], "title": h["title"],
                "page": h["page"], "heading": h["heading"]} for h in hits]
    ref = "\n".join("[c:%d] %s 第%d页：%s" % (h["cid"], h["title"], h["page"], h["snippet"])
                    for h in hits) or "（未检索到原文，请依据课程常识命题，不要编造具体数据）"

    # 取同知识点的现有题做参考，避免出重复题
    db = get_db()
    sample = db.execute(
        "SELECT stem FROM question WHERE knowledge LIKE ? ORDER BY RANDOM() LIMIT 3",
        ("%" + (knowledge or chapter or "安全") + "%",)).fetchall()
    sample_txt = "\n".join("· " + (r["stem"] or "")[:80] for r in sample) or "（无）"

    sys_prompt = ("你是《网络空间安全技术》课程的命题专家，为教师生成可直接编审的题目。"
                  "要求：题干条件充分、表述准确；客观题答案唯一、干扰项有迷惑性但不荒谬；"
                  "解析必须说明关键理由；不得编造未经核实的案例细节。\n" + QUESTION_SCHEMA_HINT)
    user_prompt = ("命题条件：\n章节：%s\n知识点：%s\n题型：%s\n难度：%s\n认知要求：%s\n适用对象：%s\n数量：%d 题\n\n"
                   "【题库现有同知识点题目，请勿重复】\n%s\n\n【课程资料片段】\n%s"
                   % (chapter or "不限", knowledge or "不限", qtype, difficulty,
                      cognitive or "不限", audience, count, sample_txt, ref))

    raw = _lesson_llm(cfg, sys_prompt, user_prompt, max_tokens=3000)
    data = lesson_extract_json(raw)
    if not data or not data.get("questions"):
        raw = _lesson_llm(cfg, sys_prompt + "\n上一次输出不是合法 JSON，请只输出 JSON。", user_prompt, 3000)
        data = lesson_extract_json(raw)
    if not data or not data.get("questions"):
        return err("命题失败：模型未返回可解析的结构，请重试", 502)

    qs = []
    for q in data["questions"][:count]:
        opts = q.get("options") or []
        stem = q.get("stem") or ""
        checks = []
        if not stem or len(stem) < 8:
            checks.append("题干过短或为空")
        if q.get("qtype") == "单选题":
            if len(opts) < 3:
                checks.append("选项少于 3 个")
            if str(q.get("answer") or "").strip().upper() not in [str(o.get("key")).upper() for o in opts]:
                checks.append("答案不在选项中")
        if not (q.get("analysis") or "").strip():
            checks.append("缺少解析")
        sims = find_similar(stem, db)
        q2 = {
            "qtype": q.get("qtype") or qtype, "stem": stem, "options": opts,
            "answer": q.get("answer") or "", "analysis": q.get("analysis") or "",
            "hint": q.get("hint") or "", "knowledge": q.get("knowledge") or knowledge,
            "difficulty": q.get("difficulty") or difficulty,
            "cognitive": q.get("cognitive") or cognitive or "理解",
            "issues": checks, "similar": sims,
        }
        qs.append(q2)
    return jsonify({"ok": True, "questions": qs, "sources": sources,
                    "note": _answer_spread_note(qs),
                    "params": {"chapter": chapter, "knowledge": knowledge, "qtype": qtype,
                               "difficulty": difficulty, "count": count, "audience": audience}})


def _answer_spread_note(qs):
    """客观题答案若过度集中，提醒教师打乱选项顺序（文档要求核对干扰项质量）。"""
    letters = [str(q.get("answer") or "").strip().upper()
               for q in qs if q.get("qtype") == "单选题"]
    if len(letters) < 3:
        return ""
    from collections import Counter
    c = Counter(letters)
    letter, n = c.most_common(1)[0]
    if n / len(letters) >= 0.6:
        return "本组单选题的正确选项集中在 %s（%d/%d），建议入库前打乱选项顺序。" % (letter, n, len(letters))
    return ""


@app.route("/api/question/save", methods=["POST"])
def question_save():
    """教师确认后入库：记录版本、来源、适用对象、审核人与状态。"""
    d = request.get_json(force=True, silent=True) or {}
    qs = d.get("questions") or []
    teacher_id = int(d.get("teacher_id") or 0)
    audience = (d.get("audience") or "").strip()
    if not qs:
        return err("没有可入库的题目")

    # 人工核对是硬门槛：AI 只负责起草，答案必须由教师逐题确认后才允许入库
    unchecked = [i + 1 for i, q in enumerate(qs) if not q.get("checked")]
    if unchecked:
        return err("第 " + "、".join(str(x) for x in unchecked) + " 题的答案还没有核对，核对后才能入库")

    db = get_db()
    now = int(time.time())
    ids = []
    for q in qs:
        cur = db.execute(
            "INSERT INTO question(qid,qtype,stem,options,answer,analysis,difficulty,knowledge,chapter,"
            "version,source_type,audience,reviewer_id,status,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("gen-" + os.urandom(6).hex(), q.get("qtype") or "单选题", q.get("stem") or "",
             json.dumps(q.get("options") or [], ensure_ascii=False),
             q.get("answer") or "", q.get("analysis") or "",
             q.get("difficulty") or "中", q.get("knowledge") or "",
             q.get("chapter") or "", 1, "generated",
             audience or q.get("audience") or "", teacher_id, "published", now))
        ids.append(cur.lastrowid)
    _record_reuse(db, d, teacher_id, "question", ids)
    db.commit()
    return jsonify({"ok": True, "ids": ids, "count": len(ids), "status": "published",
                    "reuse_linked": bool((d.get("reuse_from") or "").strip())})


@app.route("/api/question/<int:qid>", methods=["DELETE"])
def question_delete(qid):
    """教师可删除不适用题目（软删：置 status=archived，保留审计痕迹）。"""
    db = get_db()
    row = db.execute("SELECT id FROM question WHERE id=?", (qid,)).fetchone()
    if not row:
        return err("题目不存在", 404)
    db.execute("UPDATE question SET status='archived' WHERE id=?", (qid,))
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/question/mine")
def question_mine():
    """教师看自己最近入库的题（含状态与版本）。"""
    tid = int(request.args.get("teacher_id") or 0)
    db = get_db()
    rows = db.execute(
        "SELECT id,qtype,stem,difficulty,knowledge,status,version,source_type,created_at "
        "FROM question WHERE reviewer_id=? ORDER BY id DESC LIMIT 20", (tid,)).fetchall()
    return jsonify({"ok": True, "items": [dict(r) for r in rows]})


# ---------------------------------------------------------------- 教师端 · 教学成果复用（2.4）

def _parse_reuse(s):
    """复用链 key：'lesson:12' → ('lesson', 12)。"""
    m = re.match(r"^(lesson|question|assignment):(\d+)$", str(s or "").strip())
    return (m.group(1), int(m.group(2))) if m else ("", 0)


def _record_reuse(db, d, teacher_id, target_type, target_ids):
    """教师点「确认」时才落复用链；只取内容不落库，避免产生没确认过的成果。"""
    st, sid = _parse_reuse(d.get("reuse_from"))
    if not st or not target_ids:
        return 0
    now = int(time.time())
    note = (d.get("reuse_note") or "").strip()
    for tid in target_ids:
        db.execute(
            "INSERT INTO reuse(teacher_id,source_type,source_id,target_type,target_id,note,created_at) "
            "VALUES(?,?,?,?,?,?,?)", (teacher_id, st, sid, target_type, tid, note, now))
    return len(target_ids)


def _lesson_brief(data):
    secs = data.get("sections") or []
    n = sum(len(s.get("blocks") or []) for s in secs)
    return "%d 节 · %d 个要点" % (len(secs), n)


def _q_payload(r):
    """把 question 行转成可编辑的题目对象（options 统一为数组）。"""
    try:
        opts = json.loads(r["options"] or "[]")
    except Exception:
        opts = []
    return {
        "id": r["id"], "qtype": r["qtype"] or "单选题", "stem": r["stem"] or "",
        "options": opts, "answer": r["answer"] or "", "analysis": r["analysis"] or "",
        "difficulty": r["difficulty"] or "中", "knowledge": r["knowledge"] or "",
        "chapter": r["chapter"] or "", "version": r["version"] or 1,
    }


@app.route("/api/portfolio/list")
def portfolio_list():
    """成果库：教师确认过的教学稿 / 入库题 / 已发布作业，聚合检索 + 复用链。"""
    tid = int(request.args.get("teacher_id") or 0)
    typ = (request.args.get("type") or "all").strip()
    kw = (request.args.get("kw") or "").strip()
    db = get_db()
    items = []

    for r in db.execute(
        "SELECT id,version,status,data,sources,created_at FROM lesson "
        "WHERE teacher_id=? ORDER BY id DESC LIMIT 60", (tid,)).fetchall():
        try:
            data = json.loads(r["data"] or "{}")
        except Exception:
            data = {}
        try:
            src_n = len(json.loads(r["sources"] or "[]"))
        except Exception:
            src_n = 0
        items.append({
            "key": "lesson:%d" % r["id"], "type": "lesson", "type_label": "教学稿",
            "id": r["id"], "title": data.get("title") or "教学稿",
            "subtitle": data.get("subtitle") or "", "chapter": data.get("chapter") or "",
            "version": r["version"], "status": r["status"],
            "status_label": "已确认" if r["status"] == "confirmed" else "草稿",
            "saved_at": r["created_at"], "brief": _lesson_brief(data), "sources": src_n,
        })

    for r in db.execute(
        "SELECT * FROM question WHERE reviewer_id=? AND status!='archived' "
        "ORDER BY id DESC LIMIT 80", (tid,)).fetchall():
        items.append({
            "key": "question:%d" % r["id"], "type": "question", "type_label": "题目",
            "id": r["id"], "title": (r["stem"] or "题目")[:60],
            "subtitle": (r["qtype"] or "") + " · 难度 " + (r["difficulty"] or "中"),
            "chapter": r["knowledge"] or "", "version": r["version"] or 1,
            "status": r["status"],
            "status_label": {"published": "已入库", "draft": "草稿", "pending": "待审"}.get(r["status"], r["status"]),
            "saved_at": r["created_at"], "brief": "", "sources": 0,
        })

    for r in db.execute(
        "SELECT a.id,a.title,a.status,a.created_at,a.snapshot,c.name class_name "
        "FROM assignment a LEFT JOIN class c ON c.id=a.class_id "
        "WHERE a.teacher_id=? ORDER BY a.id DESC LIMIT 40", (tid,)).fetchall():
        try:
            snap = json.loads(r["snapshot"] or "[]")
        except Exception:
            snap = []
        items.append({
            "key": "assignment:%d" % r["id"], "type": "assignment", "type_label": "作业",
            "id": r["id"], "title": r["title"], "subtitle": r["class_name"] or "未指定班级",
            "chapter": "", "version": 1, "status": r["status"],
            "status_label": "已发布" if r["status"] == "published" else r["status"],
            "saved_at": r["created_at"], "brief": "%d 题 · 题目快照" % len(snap), "sources": 0,
        })

    counts = {"lesson": 0, "question": 0, "assignment": 0}
    for i in items:
        counts[i["type"]] += 1

    # 复用链：被复用次数 + 复用自哪一份成果
    rows = db.execute(
        "SELECT source_type,source_id,target_type,target_id FROM reuse WHERE teacher_id=?", (tid,)).fetchall()
    children, parent = {}, {}
    for r in rows:
        sk = "%s:%d" % (r["source_type"], r["source_id"])
        tk = "%s:%d" % (r["target_type"], r["target_id"])
        children.setdefault(sk, []).append(tk)
        parent[tk] = sk
    label = {"lesson": "教学稿", "question": "题目", "assignment": "作业"}
    for it in items:
        it["reuse_count"] = len(children.get(it["key"], []))
        pk = parent.get(it["key"], "")
        if pk:
            st2, sid2 = _parse_reuse(pk)
            it["reused_from"] = "%s #%d" % (label.get(st2, st2), sid2)
        else:
            it["reused_from"] = ""

    if typ in ("lesson", "question", "assignment"):
        items = [i for i in items if i["type"] == typ]
    if kw:
        k = kw.lower()
        items = [i for i in items if k in (i["title"] + " " + i["subtitle"] + " " + i["chapter"]).lower()]
    items.sort(key=lambda i: i["saved_at"] or 0, reverse=True)

    return jsonify({"ok": True, "items": items, "shown": len(items),
                    "counts": counts, "total": sum(counts.values()),
                    "reuse_total": len(rows)})


@app.route("/api/portfolio/detail")
def portfolio_detail():
    """成果详情：教学稿全文 / 题目 / 作业快照，用于「查看」而非直接编辑。"""
    typ = (request.args.get("type") or "").strip()
    aid = int(request.args.get("id") or 0)
    db = get_db()
    if typ == "lesson":
        r = db.execute("SELECT * FROM lesson WHERE id=?", (aid,)).fetchone()
        if not r:
            return err("成果不存在", 404)
        return jsonify({"ok": True, "type": typ,
                        "data": json.loads(r["data"] or "{}"),
                        "sources": json.loads(r["sources"] or "[]"),
                        "version": r["version"], "saved_at": r["created_at"]})
    if typ == "question":
        r = db.execute("SELECT * FROM question WHERE id=?", (aid,)).fetchone()
        if not r:
            return err("成果不存在", 404)
        return jsonify({"ok": True, "type": typ, "question": _q_payload(r),
                        "status": r["status"], "version": r["version"] or 1})
    if typ == "assignment":
        r = db.execute(
            "SELECT a.*,c.name class_name FROM assignment a LEFT JOIN class c ON c.id=a.class_id "
            "WHERE a.id=?", (aid,)).fetchone()
        if not r:
            return err("成果不存在", 404)
        subs = db.execute(
            "SELECT COUNT(DISTINCT user_id) n FROM attempt WHERE assignment_id=?", (aid,)).fetchone()["n"]
        fbs = db.execute(
            "SELECT COUNT(*) n FROM feedback WHERE assignment_id=? AND published_at>0", (aid,)).fetchone()["n"]
        return jsonify({"ok": True, "type": typ,
                        "items": json.loads(r["snapshot"] or "[]"),
                        "class_name": r["class_name"] or "", "status": r["status"],
                        "submissions": subs, "feedbacks": fbs, "saved_at": r["created_at"]})
    return err("未知成果类型")


@app.route("/api/portfolio/reuse", methods=["POST"])
def portfolio_reuse():
    """取一份已确认成果，转成新工作区可编辑的草稿内容。

    关键：这里**不落库**。教师在新工作区里改完、点了「确认保存 / 入库 / 发布」，
    由那三个接口带 reuse_from 写入 reuse 表，形成真实可追溯的复用链。
    """
    d = request.get_json(force=True, silent=True) or {}
    st, sid = _parse_reuse(d.get("source"))
    if not st:
        st = (d.get("source_type") or "").strip()
        sid = int(d.get("source_id") or 0)
    target = (d.get("target_type") or "").strip()
    if st not in ("lesson", "question", "assignment") or not sid:
        return err("请选择要复用的成果")
    if target not in ("lesson", "question", "assignment"):
        return err("请选择复用去向")

    db = get_db()
    payload, title = {}, ""
    if st == "lesson":
        r = db.execute("SELECT * FROM lesson WHERE id=?", (sid,)).fetchone()
        if not r:
            return err("成果不存在", 404)
        data = json.loads(r["data"] or "{}")
        title = data.get("title") or "教学稿"
        if target != "lesson":
            return err("教学稿只能复用为新的教学稿")
        payload = {"lesson": data, "sources": json.loads(r["sources"] or "[]"),
                   "chapter": data.get("chapter") or "", "topic": title}
    elif st == "question":
        r = db.execute("SELECT * FROM question WHERE id=?", (sid,)).fetchone()
        if not r:
            return err("成果不存在", 404)
        q = _q_payload(r)
        title = (q["stem"] or "题目")[:40]
        if target == "question":
            payload = {"questions": [q]}
        else:
            payload = {"items": [q], "title": "由题目复用的作业"}
    else:
        r = db.execute("SELECT * FROM assignment WHERE id=?", (sid,)).fetchone()
        if not r:
            return err("成果不存在", 404)
        snap = json.loads(r["snapshot"] or "[]")
        title = r["title"]
        if target == "assignment":
            payload = {"items": snap, "title": title + "（复用）"}
        else:
            payload = {"questions": snap}

    return jsonify({"ok": True, "source": "%s:%d" % (st, sid), "source_type": st,
                    "target_type": target, "title": title, "payload": payload,
                    "hint": "已载入为新草稿，确认保存后才会形成新成果并记录复用来源"})


# ---------------------------------------------------------------- 教师端 · 资料库管理（手动增删）

# 只放行能被 build_index.py 解析成「页级切片」的类型，保证索引与引用页码不缺
UPLOAD_EXT = {"txt": "txt", "md": "txt", "pdf": "pdf", "pptx": "ppt", "ppt": "ppt"}


@app.route("/api/asset/manage")
def asset_manage():
    """资料库清单：课程预置 + 教师上传，标出哪些可删（只能删自己传的）。"""
    tid = int(request.args.get("teacher_id") or 0)
    db = get_db()
    rows = db.execute("SELECT * FROM asset ORDER BY id").fetchall()
    items = []
    for r in rows:
        up = r["uploader_id"] or 0
        items.append({
            "id": r["id"], "title": r["title"], "chapter": r["chapter"],
            "kind": r["kind"], "author": r["author"] or "", "size": r["size"] or 0,
            "summary": r["summary"] or "", "filename": r["filename"],
            "index_status": r["index_status"] or "pending",
            "page_count": r["page_count"] or 0, "uploader_id": up,
            "mine": bool(up and up == tid), "preset": not up,
        })
    return jsonify({"ok": True, "items": items, "total": len(items),
                    "mine": sum(1 for i in items if i["mine"])})


@app.route("/api/asset/upload", methods=["POST"])
def asset_upload():
    """教师上传课程资料：落盘 → 登记 asset → 立刻建页级索引（检索可命中）。"""
    f = request.files.get("file")
    if not f or not f.filename:
        return err("没有选择文件")
    ext = os.path.splitext(f.filename)[1].lower().lstrip(".")
    if ext not in UPLOAD_EXT:
        return err("只支持 PDF / PPTX / TXT / MD 资料")
    kind = UPLOAD_EXT[ext]
    title = (request.form.get("title") or "").strip() or os.path.splitext(os.path.basename(f.filename))[0]
    chapter = (request.form.get("chapter") or "").strip() or "教师补充资料"
    summary = (request.form.get("summary") or "").strip()
    teacher_id = int(request.form.get("teacher_id") or 0)
    if not teacher_id:
        return err("请先登录教师账号")

    # 文件名用随机串，避免中文名 / 覆盖预置资料 / 路径穿越
    filename = "upload-%s.%s" % (uuid.uuid4().hex[:12], ext)
    path = os.path.join(ASSETS_DIR, filename)
    f.save(path)
    size = os.path.getsize(path)
    if size == 0 or size > 20 * 1024 * 1024:
        try:
            os.remove(path)
        except OSError:
            pass
        return err("文件为空或超过 20MB")

    db = get_db()
    cur = db.execute(
        "INSERT INTO asset(title,chapter,kind,author,filename,size,summary,"
        "uploader_id,mime,index_status,page_count) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (title, chapter, kind, "教师上传", filename, size, summary, teacher_id,
         f.mimetype or "", "pending", 0))
    aid = cur.lastrowid
    db.commit()
    try:
        import build_index
        row = {"id": aid, "filename": filename, "kind": kind, "title": title}
        n, note = build_index.index_asset(db, row, rebuild=True)
        db.commit()
    except Exception as e:
        n, note = 0, "索引构建失败：%s" % e
    st = db.execute("SELECT index_status FROM asset WHERE id=?", (aid,)).fetchone()
    return jsonify({"ok": True, "id": aid, "title": title, "pages": n,
                    "note": note, "index_status": st["index_status"] if st else "pending",
                    "size": size})


@app.route("/api/asset/<int:aid>/reindex", methods=["POST"])
def asset_reindex(aid):
    """重建某份资料的页级切片与倒排（内容替换、解析失败后手动补救）。"""
    db = get_db()
    r = db.execute("SELECT * FROM asset WHERE id=?", (aid,)).fetchone()
    if not r:
        return err("资料不存在", 404)
    try:
        import build_index
        n, note = build_index.index_asset(db, r, rebuild=True)
        db.commit()
    except Exception as e:
        n, note = 0, "索引构建失败：%s" % e
    return jsonify({"ok": True, "id": aid, "pages": n, "note": note})


@app.route("/api/asset/<int:aid>", methods=["DELETE"])
def asset_delete(aid):
    """只能删自己上传的资料；连同切片、倒排、物理文件一起清理。"""
    tid = int(request.args.get("teacher_id") or 0)
    db = get_db()
    r = db.execute("SELECT * FROM asset WHERE id=?", (aid,)).fetchone()
    if not r:
        return err("资料不存在", 404)
    up = r["uploader_id"] or 0
    if not up or up != tid:
        return err("只能删除自己上传的资料；课程预置资料不可删除", 403)
    db.execute("DELETE FROM chunk_term WHERE chunk_id IN "
               "(SELECT id FROM chunk WHERE asset_id=?)", (aid,))
    db.execute("DELETE FROM chunk WHERE asset_id=?", (aid,))
    db.execute("DELETE FROM asset WHERE id=?", (aid,))
    db.commit()
    try:
        os.remove(os.path.join(ASSETS_DIR, r["filename"]))
    except OSError:
        pass
    return jsonify({"ok": True, "deleted": aid, "title": r["title"]})


# ---------------------------------------------------------------- 题库

@app.route("/api/questions")
def questions():
    qtype = request.args.get("type", "").strip()
    difficulty = request.args.get("difficulty", "").strip()
    kw = request.args.get("kw", "").strip()
    page = max(1, int(request.args.get("page", 1)))
    size = min(50, max(1, int(request.args.get("size", 20))))

    sql, args = "FROM question WHERE 1=1", []
    if qtype:
        sql += " AND qtype=?"; args.append(qtype)
    if difficulty:
        sql += " AND difficulty=?"; args.append(difficulty)
    if kw:
        sql += " AND (stem LIKE ? OR knowledge LIKE ?)"
        args += ["%" + kw + "%", "%" + kw + "%"]

    db = get_db()
    total = db.execute("SELECT COUNT(*) c " + sql, args).fetchone()["c"]
    rows = db.execute(
        "SELECT id,qtype,stem,options,answer,analysis,difficulty,knowledge " + sql +
        " ORDER BY id LIMIT ? OFFSET ?", args + [size, (page - 1) * size]).fetchall()
    return jsonify({
        "ok": True, "total": total, "page": page,
        "items": [dict(r, options=json.loads(r["options"] or "[]")) for r in rows],
    })


# ---------------------------------------------------------------- 练习（作答工作区）

def _pub_question(r, with_answer=False):
    """作答前下发的题目：默认不含答案与解析 —— 答案开放由服务端决定，不靠前端隐藏。"""
    item = {
        "id": r["id"], "qtype": r["qtype"], "stem": r["stem"],
        "options": json.loads(r["options"] or "[]"),
        "difficulty": r["difficulty"] or "", "knowledge": r["knowledge"] or "",
    }
    if with_answer:
        item["answer"] = r["answer"] or ""
        item["analysis"] = r["analysis"] or ""
    return item


@app.route("/api/practice/start", methods=["POST"])
def practice_start():
    """按范围选题并创建任务，返回不含答案的题面。"""
    d = request.get_json(force=True, silent=True) or {}
    count = min(max(int(d.get("count") or 3), 1), 10)
    chapter = (d.get("chapter") or "").strip()
    difficulty = (d.get("difficulty") or "").strip()
    kw = (d.get("kw") or "").strip()
    qtype = (d.get("qtype") or "").strip()      # 学生明确说「判断题」时要照着来
    uid = int(d.get("user_id") or 0)

    def query(use_kw, use_qtype):
        sql = "SELECT id,qtype,stem,options,answer,analysis,difficulty,knowledge FROM question " \
              "WHERE status='published' AND qtype IN ('单选题','判断题') " \
              "AND options IS NOT NULL AND options NOT IN ('','[]')"
        args = []
        if use_qtype and qtype in ("单选题", "判断题"):
            sql += " AND qtype=?"; args.append(qtype)
        if chapter:
            sql += " AND chapter=?"; args.append(chapter)
        if difficulty:
            sql += " AND difficulty=?"; args.append(difficulty)
        if use_kw and kw:
            sql += " AND (stem LIKE ? OR knowledge LIKE ?)"
            args.extend(["%" + kw + "%", "%" + kw + "%"])
        sql += " ORDER BY RANDOM() LIMIT ?"
        args.append(count)
        return db.execute(sql, args).fetchall()

    db = get_db()
    # 逐级放宽，且优先保住学生最关心的「知识点」，其次才是题型：
    #   ① 知识点 + 题型 → ② 只保知识点（换题型）→ ③ 只保题型 → ④ 全课程
    rows = query(True, True)
    mode, note = "exact", ""
    if not rows and kw:
        rows = query(True, False)
        if rows:
            mode = "drop_qtype"
            note = "题库里「%s」暂时没有%s，先给你选了同知识点的%s %d 道。" % (
                kw, qtype or "这类题", rows[0]["qtype"], len(rows))
    if not rows and qtype:
        rows = query(False, True)
        if rows:
            mode = "drop_kw"
            note = "题库里还没有含「%s」的题目，先按%s给你挑了相近的 %d 道。" % (
                kw or "这个话题", qtype, len(rows))
    if not rows:
        rows = query(False, False)
        if rows:
            mode = "any"
            note = "题库里没有完全匹配的题，先按全课程挑了一组 %d 道。" % len(rows)
    if not rows:
        return err("没有符合条件的题目，换个范围试试")

    label = kw or chapter or (qtype if qtype in ("单选题", "判断题") else "") or "综合"
    title = label + " · 练习 %d 题" % len(rows)
    now = int(time.time())
    cur = db.execute(
        "INSERT INTO task(user_id,kind,title,goal,plan,status,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (uid, "answer", title, d.get("goal") or "",
         json.dumps({"count": len(rows), "chapter": chapter, "difficulty": difficulty,
                     "kw": kw, "qtype": qtype, "qids": [r["id"] for r in rows]}, ensure_ascii=False),
         "active", now, now))
    db.commit()
    return jsonify({"ok": True, "task_id": cur.lastrowid, "title": title,
                    "fallback": mode != "exact", "fallback_mode": mode, "note": note,
                    "questions": [_pub_question(r) for r in rows]})


@app.route("/api/practice/submit", methods=["POST"])
def practice_submit():
    """提交作答：判定客观题、落 attempt、返回解析。"""
    d = request.get_json(force=True, silent=True) or {}
    task_id = int(d.get("task_id") or 0)
    answers = d.get("answers") or {}
    supports = d.get("supports") or {}      # {qid: independent|hint_general|hint_key|answer_shown}
    uid = int(d.get("user_id") or 0)
    if not answers:
        return err("answers 不能为空")

    db = get_db()
    now = int(time.time())
    results = []
    right = 0
    total = 0
    for key, val in answers.items():
        row = db.execute("SELECT * FROM question WHERE id=?", (int(key),)).fetchone()
        if not row:
            continue
        your = str(val or "").strip().upper()
        std = (row["answer"] or "").strip().upper()
        # 客观题按题型判定；主观题只记录，交给教师复核（不把模型意见当结论）
        objective = row["qtype"] in ("单选题", "判断题") and bool(std)
        is_right = None
        if objective:
            total += 1
            is_right = 1 if your == std else 0
            right += is_right
        db.execute(
            "INSERT INTO attempt(task_id,user_id,question_id,answer,correct,support,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (task_id, uid, row["id"], your, is_right,
             supports.get(str(row["id"])) or "independent", now))
        sup = supports.get(str(row["id"])) or "independent"
        results.append({
            "id": row["id"], "your": your, "correct": std if objective else "",
            "is_right": is_right, "objective": objective,
            "qtype": row["qtype"], "stem": row["stem"],
            "options": json.loads(row["options"] or "[]"),
            "analysis": row["analysis"] or "",
            "knowledge": row["knowledge"] or "",
            "support": sup, "supportLabel": SUPPORT_LABEL.get(sup, sup),
        })
    if task_id:
        db.execute("UPDATE task SET updated_at=? WHERE id=?", (now, task_id))
    db.commit()
    return jsonify({"ok": True, "results": results,
                    "summary": {"total": total, "right": right,
                                "rate": (round(right * 100.0 / total) if total else None)}})


@app.route("/api/tasks")
def task_list():
    uid = int(request.args.get("user_id") or 0)
    db = get_db()
    rows = db.execute(
        "SELECT id,kind,title,goal,status,created_at,updated_at FROM task "
        "WHERE user_id=? ORDER BY updated_at DESC LIMIT 30", (uid,)).fetchall()
    return jsonify({"ok": True, "items": [dict(r) for r in rows]})


@app.route("/api/questions/stats")
def question_stats():
    db = get_db()
    by_type = db.execute("SELECT qtype, COUNT(*) c FROM question GROUP BY qtype ORDER BY c DESC").fetchall()
    by_diff = db.execute("SELECT difficulty, COUNT(*) c FROM question GROUP BY difficulty").fetchall()
    return jsonify({"ok": True,
                    "total": sum(r["c"] for r in by_type),
                    "byType": [dict(r) for r in by_type],
                    "byDifficulty": [dict(r) for r in by_diff]})


# ---------------------------------------------------------------- LLM 转发

# 各服务商的默认接入参数（OpenAI 兼容协议，只改 endpoint / model 即可换家）
LLM_PRESETS = {
    "deepseek": {
        "endpoint": "https://api.deepseek.com/chat/completions",
        "model": "deepseek-chat",
        "label": "DeepSeek",
    },
    "siliconflow": {
        "endpoint": "https://api.siliconflow.cn/v1/chat/completions",
        "model": "Qwen/Qwen3-8B",
        "label": "硅基流动",
    },
}


def load_llm_cfg():
    """读取大模型配置：环境变量优先，其次 config.local.json，最后用预设默认值。

    可配置项：provider(deepseek|siliconflow) / llm_key / llm_model / llm_endpoint
    Key 只留在服务端，不下发浏览器。
    """
    cfg = {}
    # 顺序：exe 同级的 config.local.json（可随时替换）→ 打包进 exe 的默认配置
    for path in (os.path.join(BASE_DIR, "config.local.json"),
                 os.path.join(RES_DIR, "config.local.json")):
        if os.path.exists(path):
            try:
                cfg = json.load(open(path, encoding="utf-8")) or {}
            except Exception:
                cfg = {}
            if cfg:
                break

    provider = (
        os.environ.get("ZA_LLM_PROVIDER") or cfg.get("provider") or ""
    ).strip().lower() or "siliconflow"
    preset = LLM_PRESETS.get(provider, LLM_PRESETS["siliconflow"])

    key = (
        os.environ.get("ZA_LLM_KEY") or os.environ.get("ZA_SF_KEY") or cfg.get("llm_key") or ""
    ).strip()

    return {
        "provider": provider,
        "label": preset["label"],
        "key": key,
        # 旧字段 ZA_SF_KEY 保留兼容
        "endpoint": (os.environ.get("ZA_LLM_ENDPOINT") or cfg.get("llm_endpoint") or preset["endpoint"]).strip(),
        "model": (os.environ.get("ZA_LLM_MODEL") or cfg.get("llm_model") or preset["model"]).strip(),
    }


def load_llm_key():
    return load_llm_cfg()["key"]


def load_course_intro():
    """读取课程简介，作为系统提示词的课程上下文（AI「能读到课程资料」的第一层）。"""
    path = os.path.join(ASSETS_DIR, "课程简介.txt")
    if os.path.exists(path):
        try:
            return open(path, encoding="utf-8").read().strip()
        except Exception:
            pass
    return ""


def _reco_fallback(sources, body):
    """模型一条 [[r:]] 都没写时，服务端补一张「继续学习推荐」。

    只从「检索到、但本轮没有被 [[c:]] 用作依据」的来源里挑一条，
    保证：① 两类卡稳定可见；② 绝不把未使用的材料标成已使用证据；
    ③ 编号/页码全部来自检索结果，不是模型或服务端编的。
    """
    if "[[r:" in (body or ""):
        return ""
    used = set(re.findall(r"\[\[c:(\d+)\]\]", body or ""))
    pool = [s for s in sources if str(s.get("cid")) not in used]
    if not pool:
        return ""
    s = pool[0]
    heading = re.sub(r"[\[\]|｜]", "", (s.get("heading") or "").strip())
    title = re.sub(r"[\[\]|｜]", "", (s.get("title") or "").strip())[:24]
    note = ("这份资料的「%s」和刚才的问题相关，可以接着看看。" % heading) if heading \
        else ("《%s》这一页和刚才的问题相关，可以作为延伸阅读。" % title)
    return "\n\n[[r:%s|%s]]" % (s.get("cid"), note)


@app.route("/api/llm/chat", methods=["POST"])
def llm_chat():
    cfg = load_llm_cfg()
    key = cfg["key"]
    if not key:
        return err("服务端未配置 LLM Key（编辑 server/config.local.json 的 llm_key 字段）", 501)

    d = request.get_json(force=True, silent=True) or {}
    messages = d.get("messages") or []
    role = d.get("role") or "student"
    use_kb = d.get("use_kb", True)
    review = d.get("review") or None      # {stage, topic}：复习巩固的分步指令
    records = d.get("records") or None    # 学习记录：由服务端查询得到，供智能体组织说明
    eval_data = d.get("eval_data") or None  # 学情评价：按知识点命中的支持条件
    if not messages:
        return err("messages 不能为空")

    intro = load_course_intro()

    # ---- 检索课程资料：页码只从 chunk 表来，模型无权自造 ----
    sources = []
    kb_block = ""
    if use_kb:
        last_user = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                last_user = (m.get("content") or "").strip()
                break
        if last_user:
            hits = search_chunks(last_user, limit=6)
            if hits:
                lines = []
                for h in hits:
                    sources.append({
                        "cid": h["cid"], "asset_id": h["asset_id"],
                        "title": h["title"], "page": h["page"],
                        "kind": h["kind"], "heading": h["heading"],
                    })
                    lines.append("[c:%d] %s · %s 第%d页：%s" % (
                        h["cid"], h["title"], h["heading"] or "", h["page"], h["snippet"]))
                if (d.get("role") or "student") == "teacher":
                    # 教师端备课/命题走专用接口；这里只保留可核对的依据标记
                    cite_rules = (
                        "\n\n引用规则：用到某段原文时，在相应句子后写 [[c:编号]]；"
                        "只能使用上面出现的编号，禁止自行编写页码、资料名称或出处。"
                        "没有检索到依据时，直接说明「课程资料中未找到相关依据」并给出通用解释，不要编造引用。"
                    )
                else:
                    cite_rules = (
                        "\n\n【回答引用与继续学习推荐必须分开】系统严格区分两类资料：\n"
                        "1) 回答引用 = 本次解释真正用到的依据。在相应句子后写 [[c:编号]]。\n"
                        "2) 继续学习推荐 = 适合学生进一步阅读、但本轮解释并未直接使用的材料。"
                        "只在回答最后另起一段写 [[r:编号|与当前问题的关系]]，"
                        "竖线后用一句自然的话说明它和刚才这个问题的关系（例如「这页有一张两种机制的对照表，可以结合刚才的例子看」）。"
                        "一行一条，最多 2 条；没有合适的就不写。\n"
                        "3) 同一编号可以同时出现在两类里，但**仅被推荐、没有用来支撑本次解释的资料，绝对不能写 [[c:编号]]**。"
                        "宁可不推荐，也不要把推荐材料标成已经使用的证据。\n"
                        "4) 编号只能取自上面列出的片段，禁止自行编写页码、资料名称或出处；"
                        "没有检索到依据时，直接说明「课程资料中未找到相关依据」并给出通用解释，不要编造引用。\n"
                        "5) 若资料不足、版本冲突或问题超出课程依据，明确说明情况，并通过继续提问或建议请教师答疑来补充，不要硬凑引用。"
                    )
                kb_block = (
                    "\n\n【课程资料片段】以下是从本课程资料中检索到的原文，编号即引用 id：\n"
                    + "\n".join(lines) + cite_rules
                )

    base = (
        "你是「知安」，《网络空间安全技术》课程智能体，扮演耐心的课程助教。"
        "回答使用简体中文，结构化表达（要点、表格、代码块），必要时引入法律与思政视角，"
        "提醒安全实验须在授权环境内进行。"
        "讲解要从学生的具体问题出发；对易混淆内容用比较和反例，对机制用分步说明。"
        "\n\n【课程简介】\n" + intro
        if role != "teacher" else
        "你是「知安」，《网络空间安全技术》课程的教师教学辅助智能体，协助备课、命题、批阅与学情分析。"
        "输出结构清晰、可直接用于课堂的文稿，主动给出思政切入点与分层建议；"
        "涉及案例事实时标明出处，不要编造未经核实的案例或法律条文原文。"
        "\n\n【课程简介】\n" + intro
    )
    sys_prompt = base + kb_block

    # 学习记录：把真实记录交给模型组织说明，但严禁推断记录以外的事
    if records:
        try:
            brief = {
                "任务": [{"类型": t.get("kind"), "标题": t.get("title"),
                          "状态": t.get("status"),
                          "时间": time.strftime("%m-%d %H:%M", time.localtime(t.get("updated_at") or 0))}
                         for t in (records.get("tasks") or [])],
                "作答": records.get("attempts") or {},
                "最近答错的题": [{"题干": (w.get("stem") or "")[:60],
                                  "知识点": w.get("knowledge") or ""}
                                 for w in (records.get("wrong") or [])],
                "上次复习": ((records.get("lastReview") or {}).get("title") or "无"),
            }
            sys_prompt += (
                "\n\n【学生真实学习记录】以下是系统从数据库查到的记录，不是推测：\n"
                + json.dumps(brief, ensure_ascii=False, indent=1) +
                "\n说明规则：只依据上面的记录回答；记录里没有的内容一律说「没有相关记录」，不要推测学生学过什么。"
                "「已完成」只能指记录里状态为 done 的任务；单次答对不等于掌握，表述时用「本次正确」而不是「已掌握」。"
                "涉及上次复习时，说明上次复习的主题与时间，并询问是否从那里继续。输出控制在 260 字以内，"
                "可以先用一句话给结论，再列 2~4 条具体记录作为依据。"
            )
        except Exception:
            pass

    # 学情评价：把「在何种条件下完成何种表现」交给模型解释，不许上调等级
    if eval_data:
        try:
            lines = []
            for it in (eval_data.get("items") or [])[:6]:
                lines.append("- %s：%s（%s）" % (it.get("kp"), it.get("level"), it.get("basis")))
            sys_prompt += (
                "\n\n【学生学情评价（系统按作答与提示记录生成）】\n" + "\n".join(lines) +
                "\n说明规则：解释时只能复述上面的等级与依据，不得把「提示下能够完成」升格成「掌握」，"
                "也不得由单次表现推断整章能力。建议要具体、可执行（例如先补哪个条件、再做哪类题）。"
                "如果上面的等级是「证据尚不足」，直接说明还需要怎样的观察才能判断，不要编造学情。"
                "输出控制在 300 字以内，可分「现状 / 依据 / 下一步」三段。"
            )
        except Exception:
            pass

    # 复习巩固：按「先回忆 → 再反馈 → 补遗漏 → 再应用」强制分步，避免一次性倒答案
    if review:
        stage = int(review.get("stage") or 1)
        topic = (review.get("topic") or "").strip()
        label, rule = REVIEW_STAGES.get(stage, REVIEW_STAGES[1])
        sys_prompt += (
            "\n\n【复习巩固模式 · 当前" + label + "】复习主题：" + (topic or "由学生指定") +
            "\n" + rule +
            "\n不要跳步、不要提前给出后续步骤的内容；学生若明确要求直接给答案，也要先说明「先自己过一遍更有用」，再按本步要求回应。"
        )

    payload = {
        "model": cfg["model"],
        "messages": [{"role": "system", "content": sys_prompt}] + messages[-12:],
        "stream": True, "max_tokens": 2048, "temperature": 0.7,
    }

    # 学生端普通问答才补推荐；复习 / 记录 / 学情 / 教师端各有节奏，不硬塞
    can_reco = ((d.get("role") or "student") != "teacher"
                and not review and not records and not eval_data and bool(sources))

    def gen():
        # 先推送引用来源清单，前端据此把 [[c:id]] / [[r:id]] 渲染成两类卡
        if sources:
            yield "data: " + json.dumps({"sources": sources}, ensure_ascii=False) + "\n\n"
        # 模型偶发 5xx：在「还没吐出正文」之前退避重试，避免整轮对话回退成演示回复
        last_err = ""
        for attempt in range(3):
            sent = False
            body = []
            try:
                with requests.post(
                    cfg["endpoint"],
                    headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
                    json=payload, stream=True, timeout=120,
                ) as r:
                    if r.status_code == 200:
                        for line in r.iter_lines(decode_unicode=True):
                            if not line:
                                continue
                            # 累积正文：判断模型有没有自己写「继续学习推荐」
                            if line.startswith("data:") and "[DONE]" not in line:
                                try:
                                    _o = json.loads(line[5:].strip())
                                    _c = ((_o.get("choices") or [{}])[0]
                                          .get("delta", {}).get("content"))
                                    if _c:
                                        body.append(_c)
                                except Exception:
                                    pass
                            # [DONE] 之前补帧：模型没写推荐时，只从「未被引用」的来源里挑一条
                            if "[DONE]" in line and can_reco:
                                extra = _reco_fallback(sources, "".join(body))
                                if extra:
                                    yield "data: " + json.dumps(
                                        {"choices": [{"delta": {"content": extra}}]},
                                        ensure_ascii=False) + "\n\n"
                            sent = True
                            yield line + "\n\n"
                        return
                    detail = ""
                    try:
                        detail = r.text[:300]
                    except Exception:
                        pass
                    last_err = "%s 返回 %s %s" % (cfg["label"], r.status_code, detail)
                    if r.status_code not in (429, 500, 502, 503, 504) or attempt == 2:
                        break
            except Exception as e:
                last_err = "模型调用失败：" + str(e)
                if sent or attempt == 2:
                    break        # 已有正文再重试会重复输出，只能如实报错
            time.sleep(2 * (attempt + 1))
        yield "data: " + json.dumps({"error": last_err or "模型调用失败"}, ensure_ascii=False) + "\n\n"

    return Response(stream_with_context(gen()), content_type="text/event-stream; charset=utf-8")


@app.route("/api/llm/info", methods=["GET"])
def llm_info():
    """给前端/排查用：告诉当前接的是哪家模型（不含 Key）。"""
    cfg = load_llm_cfg()
    return jsonify({
        "ok": True,
        "provider": cfg["provider"],
        "label": cfg["label"],
        "model": cfg["model"],
        "configured": bool(cfg["key"]),
    })



# ---------------------------------------------------------------- 启动

def _port_busy(port):
    import socket
    sk = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sk.settimeout(0.6)
    try:
        return sk.connect_ex(("127.0.0.1", port)) == 0
    finally:
        sk.close()


if __name__ == "__main__":
    # 双击 exe 时最常见的误会：上一个窗口没关，又启动了一次 → 端口冲突闪退
    if _port_busy(PORT):
        print("!" * 56)
        print("  端口 %d 已被占用：多半是已经有一个「知安课程智能体」窗口在运行。" % PORT)
        print("  请直接访问  http://127.0.0.1:%d  查看；或先关掉那个旧窗口再启动本程序。" % PORT)
        print("!" * 56)
        try:
            import webbrowser
            webbrowser.open("http://127.0.0.1:%d/" % PORT)
        except Exception:
            pass
        if FROZEN:
            try:
                input("按回车键关闭本窗口…")
            except Exception:
                pass
        sys.exit(0)
    init_db()
    _c = load_llm_cfg()
    print("=" * 56)
    print("  知安课程智能体 · 后端已启动")
    print("  监听地址:  %s:%d" % (HOST, PORT))
    print("  访问入口:  http://127.0.0.1:%d" % PORT)
    print("  数据库:    " + DB_PATH)
    print("  运行模式:  " + ("打包 exe" if FROZEN else "源码启动"))
    print("  大模型:    " + _c["label"] + " / " + _c["model"])
    print("  LLM Key:   " + ("已配置（" + _c["key"][:6] + "…" + _c["key"][-4:] + "）"
                             if _c["key"] else "未配置（前端自动用演示回复）"))
    print("=" * 56)
    if FROZEN:                     # 双击 exe 时自动拉起浏览器，省得手输地址
        try:
            import threading
            import webbrowser
            threading.Timer(1.5, lambda: webbrowser.open("http://127.0.0.1:%d/" % PORT)).start()
        except Exception:
            pass
    app.run(host=HOST, port=PORT, threaded=True)
