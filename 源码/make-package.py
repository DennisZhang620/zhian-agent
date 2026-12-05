# -*- coding: utf-8 -*-
"""把项目打成一份可分发的 zip（不含 API Key、不含中间产物与截图）。

产物：
    zhian/分发版/知安课程智能体-分发版/     （目录）
    zhian/分发版/知安课程智能体-分发版.zip   （约 230MB）

分层思路：
    可运行版/  ← dist 全量（双击 exe 即用，对方不需要装 Python）
    源码/      ← 后端源码 + 前端源码 + 构建/回归脚本（资料库复用可运行版那份，避免重复 164MB）
    离线演示版/ ← 单文件 HTML，没服务器也能演示对话
    文档/      ← 作品大纲 docx / pdf

用法：python make-package.py [--no-zip]
"""
import os
import shutil
import sys
import time
import zipfile

sys.stdout.reconfigure(encoding="utf-8")

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT_ROOT = os.path.join(ROOT, "分发版")
PKG = os.path.join(OUT_ROOT, "知安课程智能体-分发版")
ZIP = os.path.join(OUT_ROOT, "知安课程智能体-分发版.zip")

# 源码层：这些文件/目录直接拷进去
SOURCE_FILES = [
    "server/app.py",
    "server/requirements.txt",
    "server/config.example.json",
    "build-standalone.py",
    "build-exe.py",
    "build-deploy.py",
    "make-outline.py",
    "make-package.py",
]
SOURCE_GLOBS = ["check-*.py"]

# 明确排除（不进任何一层）
SKIP_NAMES = {".DS_Store", "Thumbs.db", "__pycache__", ".secrets", "build", "deploy-site"}


def say(msg):
    print(msg, flush=True)


def size_of(path):
    if os.path.isfile(path):
        return os.path.getsize(path)
    total = 0
    for r, _, fs in os.walk(path):
        for f in fs:
            try:
                total += os.path.getsize(os.path.join(r, f))
            except OSError:
                pass
    return total


def copytree(src, dst, skip=None):
    """复制目录，按名字跳过无用文件（不整体删除目标，避免误删）。"""
    skip = skip or set()
    os.makedirs(dst, exist_ok=True)
    for entry in os.scandir(src):
        if entry.name in SKIP_NAMES or entry.name in skip:
            continue
        s, d = entry.path, os.path.join(dst, entry.name)
        if entry.is_dir():
            copytree(s, d, skip)
        else:
            shutil.copy2(s, d)


def blank_keys(pkg):
    """打包后清空包内所有 config.local.json 的 Key —— 源文件不动，只清副本。
    以后即使源配置里填了 Key，也不会误发出去。"""
    import json
    n = 0
    for r, _, fs in os.walk(pkg):
        for f in fs:
            if f not in ("config.local.json", "config.json"):
                continue
            path = os.path.join(r, f)
            try:
                cfg = json.load(open(path, encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(cfg, dict) or "llm_key" not in cfg:
                continue
            if cfg.get("llm_key"):
                cfg["llm_key"] = ""
                cfg["_note"] = ("填入你自己的 API Key 后重启服务即可使用大模型；"
                                "留空仍可使用检索、批阅、学情、练习（对话走本地演示回答）")
                json.dump(cfg, open(path, "w", encoding="utf-8"),
                          ensure_ascii=False, indent=2)
                n += 1
    return n


def build_usage(pkg):
    """写使用说明（对方拿到先看这个）。"""
    text = """# 知安 · 课程智能体（分发版）

面向《网络空间安全技术》课程的对话式教学智能体：学生提问、按需练习、错因解析，
教师 AI 命题（必须人工核对）、批改作业、班级学情。

---

## 一、最快上手（不需要安装任何东西）

1. 打开 `可运行版/` 文件夹
2. 双击 `知安课程智能体.exe`
3. 会弹出一个黑色窗口——**它就是服务本身，不要关**；约 2 秒后浏览器自动打开
4. 用下面的账号登录

| 身份 | 账号 | 密码 |
|---|---|---|
| 学生 | student@zhian.edu.cn | Zhian2026 |
| 教师 | teacher@zhian.edu.cn | Zhian2026 |

**教师账号是课程管理员**：右上头像 →「教师注册审核」，可以审核其他教师注册。

用完直接关掉黑色窗口即可停止。

### 三点提醒

- 整个 `可运行版` 文件夹要一起拷，**不能只拷 exe**；也不要在压缩包里直接双击，先解压
- 首次运行 Windows 可能提示「已保护你的电脑」，点**更多信息 → 仍要运行**
- 只支持 64 位 Windows（Win10 / Win11）

---

## 二、关于大模型

包里的 `config.local.json` 是**空模板**，没有 API Key。
不填也能用：检索课程资料、看引用页码、做练习判分、批改作业、看学情、AI 命题的界面流程都正常，
**对话会走内置的本地演示回答**（按课程知识点组织的示例内容）。

想接真的大模型，两种方式：

**方式一（推荐，改文件）**
打开 `可运行版/config.local.json`，把 Key 填到 `llm_key` 里，保存后**重启 exe**：

```json
{
  "provider": "deepseek",
  "llm_key": "sk-你自己的key",
  "llm_model": "deepseek-chat"
}
```

**方式二（改前端，直连）**
`可运行版/zhian-login/assets/config.js` 里 `llm.apiKey` 填硅基流动的 Key。

> Key 只存在本地，不会上传任何地方。目录里的 `config.example.json` 是同样的模板。

---

## 三、目录说明

```
知安课程智能体-分发版/
├─ 使用说明.md            ← 本文件
├─ 可运行版/               ← 双击即用（≈244MB）
│   ├─ 知安课程智能体.exe
│   ├─ _internal/          Python 运行时与依赖，别动
│   ├─ zhian-login/        前端页面
│   ├─ assets-lib/         课程资料 14 份（教材/讲义/题库），检索与引用靠它
│   ├─ zhian.db            演示数据（账号、班级、作业、作答、答疑）
│   └─ config.local.json   大模型配置（空模板）
├─ 源码/                   ← 想改代码看这里
│   ├─ server/app.py       后端（Flask + SQLite，一个文件搞定）
│   ├─ server/requirements.txt
│   ├─ zhian-login/        前端（原生 JS，无框架、无构建步骤）
│   ├─ build-*.py          离线包 / exe / 部署目录 的构建脚本
│   ├─ check-*.py          16 套浏览器端回归测试
│   └─ make-outline.py     作品大纲文档生成
├─ 离线演示版/             ← 单文件 HTML，双击就能看对话演示
└─ 文档/                   ← 作品大纲（Word / PDF）
```

### 从源码跑起来

```bash
cd 源码
pip install -r server/requirements.txt
# 资料库在 ../可运行版/assets-lib，复制过来：
#   Windows: xcopy ..\可运行版\assets-lib server\assets-lib /E /I
cd server && python app.py          # 默认 http://127.0.0.1:8787
```

也可指定端口：`python app.py 8000` 或 `启动后端.bat 8000`。

---

## 四、功能速览

**学生端**
- 提问即答，回答末尾附「回答依据」（章节 + 页码），点开可核对原文
- 「继续学习推荐」直接打开对应课件页
- 「帮我出 5 道密码学的判断题」→ 先给练习计划 → 展开作答 → 提交即判分、给错因与解析
- 没解决的问题可一键「转给老师答疑」，老师回复后在「我的提问」查看

**教师端**
- 「根据第 3 章出一套 XSS 课堂练习」→ AI 起草并标「AI 生成」→ **逐题核对答案后才能入库**
- 批改作业：摊开完整选项，正确项绿标、学生错选红标，直接看到错在哪
- 班级学情：正确率、提交率、薄弱知识点、需关注学生，可一键跳去批阅
- 教师注册审核（管理员）：通过 / 驳回，通过后对方才能登录

---

## 五、数据说明

- 自带的是**演示数据**：2 个班级、约 30 个账号、4 份作业、300 余道题、14 份资料
- 所有操作都写在本目录的 `zhian.db`，删掉它就恢复初始状态（下次启动会重建演示数据）
- 备份 = 直接复制 `zhian.db` 和 `assets-lib/`

---

## 六、常见问题

**双击 exe 闪退 / 提示端口被占用**
多半是已经开了一个窗口。先访问 http://127.0.0.1:8787 看是否已在运行，或关掉旧窗口重试。

**页面打不开、一直白屏**
确认黑色窗口还在；地址是 `http://127.0.0.1:8787`（不是 https）。

**对话回答很短、像模板**
就是没配 API Key，走的是本地演示回答，属正常。填 Key 后重启即可。

**杀毒软件报毒**
PyInstaller 打包的程序常见误报，加到信任列表即可（源码可自行审查）。
"""
    path = os.path.join(pkg, "使用说明.md")
    open(path, "w", encoding="utf-8").write(text)
    return path


def main():
    do_zip = "--no-zip" not in sys.argv
    t0 = time.time()
    os.makedirs(OUT_ROOT, exist_ok=True)

    if os.path.isdir(PKG):
        # 不整体 rm（大批量删除可能被拦），先改名留底
        old = PKG + "-旧-" + time.strftime("%H%M%S")
        os.rename(PKG, old)
        say("已有同名目录，改名为：" + os.path.basename(old))

    os.makedirs(PKG, exist_ok=True)

    # ---- 1. 可运行版
    dist = os.path.join(ROOT, "dist", "知安课程智能体")
    if not os.path.isdir(dist):
        say("[错误] 找不到可运行版：" + dist + "（先跑 python build-exe.py）")
        return 1
    say("[1/4] 复制可运行版…")
    copytree(dist, os.path.join(PKG, "可运行版"))
    say("      %.0f MB" % (size_of(os.path.join(PKG, "可运行版")) / 1048576))

    # ---- 2. 源码
    say("[2/4] 复制源码…")
    src_out = os.path.join(PKG, "源码")
    os.makedirs(os.path.join(src_out, "server"), exist_ok=True)
    for rel in SOURCE_FILES:
        s = os.path.join(ROOT, rel.replace("/", os.sep))
        if not os.path.exists(s):
            say("      跳过（不存在）：" + rel); continue
        dst = os.path.join(src_out, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(s, dst)
    import glob
    for pat in SOURCE_GLOBS:
        for s in glob.glob(os.path.join(ROOT, pat)):
            shutil.copy2(s, os.path.join(src_out, os.path.basename(s)))
    copytree(os.path.join(ROOT, "zhian-login"), os.path.join(src_out, "zhian-login"))
    say("      %.1f MB" % (size_of(src_out) / 1048576))

    # ---- 3. 离线演示版 + 文档
    say("[3/4] 复制离线演示版与文档…")
    off = os.path.join(ROOT, "离线演示版")
    if os.path.isdir(off):
        copytree(off, os.path.join(PKG, "离线演示版"))
    docs = os.path.join(PKG, "文档")
    os.makedirs(docs, exist_ok=True)
    for name in ("知安课程智能体-作品大纲.docx", "知安课程智能体-作品大纲.pdf"):
        s = os.path.join(ROOT, name)
        if os.path.exists(s):
            shutil.copy2(s, os.path.join(docs, name))

    # ---- 4. 说明 + 清空 Key（源文件不动，只清包内副本）
    say("[4/4] 写使用说明并检查 Key…")
    build_usage(PKG)
    cleared = blank_keys(PKG)
    say("      已清空包内 %d 处配置的 Key（源配置文件未改动）" % cleared)

    total = size_of(PKG)
    say("")
    say("目录已生成：%s  （%.0f MB）" % (PKG, total / 1048576))

    if do_zip:
        say("正在压缩…（PDF/PPTX 压缩率低，需要一两分钟）")
        if os.path.exists(ZIP):
            os.remove(ZIP)
        n = 0
        with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for r, dirs, files in os.walk(PKG):
                dirs[:] = [d for d in dirs if d not in SKIP_NAMES]
                for f in files:
                    p = os.path.join(r, f)
                    z.write(p, os.path.relpath(p, OUT_ROOT))
                    n += 1
        say("zip 完成：%s  （%.0f MB，%d 个文件）"
            % (ZIP, os.path.getsize(ZIP) / 1048576, n))

    say("用时 %.1f 秒" % (time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
