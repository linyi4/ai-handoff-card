# -*- coding: utf-8 -*-
"""AI 交接卡 —— 把一个项目的现状压成一段话，粘给任何 AI 当开场白。

双击桌面「AI交接卡」打开界面。
命令行：
    交接卡.py --build "D:\\某个项目"     打印到控制台
    交接卡.py --build "D:\\某个项目" --save   顺手存成 交接卡.md
    交接卡.py --selftest                只验逻辑，不弹窗
"""
import datetime
import hashlib
import json
import os
import re
import sys

DSH_HOME = os.path.join(os.path.expanduser("~"), ".dsh")
MEM_DIR = os.path.join(DSH_HOME, "memories")
USAGE_PATH = os.path.join(DSH_HOME, ".dshw-usage.json")

SKIP_DIRS = {
    ".git", "__pycache__", "node_modules", ".venv", "venv", "env",
    ".idea", ".vscode", "dist", "build", ".dsh-pilot", ".next", "target",
}
SKIP_SUFFIX = (".pyc", ".pyo", ".log", ".tmp", ".bak")


# ---------------- 项目身份与记忆 ----------------

def project_id(path):
    """DSH 的项目记忆目录名 = sha1(路径)[:12]。"""
    return hashlib.sha1(path.encode("utf-8")).hexdigest()[:12]


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def parse_entries(text):
    """记忆文件用单独一行 § 分隔。"""
    out = []
    for chunk in re.split(r"(?m)^\s*§\s*$", text):
        chunk = chunk.strip()
        if chunk:
            out.append(chunk.replace("\n", " ").strip())
    return out


def read_entries(path):
    return parse_entries(_read(path))


def memory_entries(path, track):
    pid = project_id(path)
    base = os.path.join(MEM_DIR, "projects", pid)
    if track == "key":
        return read_entries(os.path.join(base, "KEY.md"))
    if track == "project":
        return read_entries(os.path.join(base, "MEMORY.md"))
    if track == "user":
        return read_entries(os.path.join(MEM_DIR, "USER.md"))
    if track == "daily":
        today = datetime.date.today().isoformat()
        return read_entries(os.path.join(MEM_DIR, "daily", today + ".md"))
    return []


# ---------------- 目录与文件 ----------------

def walk(path, max_depth=2):
    """返回 [(相对路径, 是否目录, 修改时间, 大小)]，跳过缓存目录。"""
    items = []

    def go(cur, rel, depth):
        if depth > max_depth:
            return
        try:
            names = sorted(os.listdir(cur))
        except OSError:
            return
        for name in names:
            if name in SKIP_DIRS or name.startswith("."):
                continue
            full = os.path.join(cur, name)
            relpath = os.path.join(rel, name) if rel else name
            try:
                st = os.stat(full)
            except OSError:
                continue
            if os.path.isdir(full):
                items.append((relpath, True, st.st_mtime, 0))
                go(full, relpath, depth + 1)
            else:
                items.append((relpath, False, st.st_mtime, st.st_size))

    go(path, "", 1)
    return items


def recent_files(items, count=10):
    files = [x for x in items if not x[1] and not x[0].lower().endswith(SKIP_SUFFIX)]
    files.sort(key=lambda x: x[2], reverse=True)
    return files[:count]


def count_files(items):
    return len([x for x in items if not x[1]])


def render_tree(items, limit=40):
    lines = []
    for rel, is_dir, _mtime, _size in items[:limit]:
        depth = rel.count(os.sep)
        pad = "  " * depth
        lines.append(pad + os.path.basename(rel) + ("/" if is_dir else ""))
    if len(items) > limit:
        lines.append("…（还有 {} 项没列）".format(len(items) - limit))
    return "\n".join(lines)


def age_text(ts):
    gap = datetime.datetime.now().timestamp() - ts
    if gap < 3600:
        return "{} 分钟前".format(max(int(gap // 60), 1))
    if gap < 86400:
        return "{} 小时前".format(int(gap // 3600))
    return "{} 天前".format(int(gap // 86400))


def project_brief(path):
    """从 README / 说明.md 抓第一段，作为「这个项目是什么」。"""
    for name in ("README.md", "readme.md", "说明.md", "README.txt"):
        full = os.path.join(path, name)
        if not os.path.exists(full):
            continue
        text = _read(full)
        text = re.sub(r"```.*?```", "", text, flags=re.S)
        lines = [x.strip() for x in text.splitlines()]
        buf, started = [], False
        for line in lines:
            if line.startswith("#"):
                if started:
                    break
                started = True
                continue
            if not line:
                if buf:
                    break
                continue
            buf.append(line)
        if buf:
            return " ".join(buf)[:400]
    return ""


def usage_line():
    try:
        with open(USAGE_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return ""
    today = data.get("todayUsage")
    balance = data.get("lastBalance")
    bits = []
    if isinstance(today, (int, float)):
        bits.append("今日已花 ¥{:.2f}".format(today))
    if isinstance(balance, (int, float)):
        bits.append("余额 ¥{:.2f}".format(balance))
    return "　·　".join(bits)


def project_keywords(path, items):
    """项目相关的词：项目名 + 根目录下的文件/目录名。"""
    words = set()
    name = os.path.basename(os.path.abspath(path).rstrip("\\/"))
    if len(name) >= 2:
        words.add(name)
    for rel, _is_dir, _m, _s in items:
        if rel.count(os.sep) == 0:
            stem = os.path.splitext(os.path.basename(rel))[0]
            if len(stem) >= 2:
                words.add(stem)
    return words


def relevant_entries(entries, path, items, count):
    """只留下跟这个项目有关的记忆，免得把无关的坑全贴给 AI。"""
    if not entries or count <= 0:
        return []
    words = project_keywords(path, items)
    # 单字母目录（b/e/i/l/p 这类）会把所有英文都命中，直接踢掉
    words = {w for w in words if len(w) >= 2 and not (w.isascii() and len(w) < 3)}
    path_low = os.path.abspath(path).lower()
    scored = []
    for idx, text in enumerate(entries):
        clean = re.sub(r"\[summary:[^\]]*\]\s*", "", text).strip()
        low = clean.lower()
        score = 0
        if path_low and path_low in low:
            score += 5
        for word in words:
            if word.lower() in low:
                score += 2 if len(word) >= 3 else 1
        scored.append((score, idx, clean))
    hit = [x for x in scored if x[0] > 0]
    if not hit:
        return []
    # 跟这个项目贴得最紧的优先，同分取更新的
    hit.sort(key=lambda x: (x[0], x[1]), reverse=True)
    picked = sorted(hit[:count], key=lambda x: x[1])
    return [x[2] for x in picked]


def root_docs(path, limit=3):
    """根目录的说明性文档，让 AI 知道去哪查细节。"""
    docs = []
    try:
        names = sorted(os.listdir(path))
    except OSError:
        return docs
    for name in names:
        if not name.lower().endswith(".md"):
            continue
        full = os.path.join(path, name)
        if not os.path.isfile(full):
            continue
        text = _read(full)
        title = ""
        for line in text.splitlines():
            if line.startswith("#"):
                title = line.lstrip("#").strip()
                break
        docs.append((name, title, len(text)))
        if len(docs) >= limit:
            break
    return docs


# ---------------- 拼卡 ----------------

PLANS = [
    {"tree": 40, "recent": 10, "key": 8, "proj": 5, "user": 6, "daily": 3, "ent": 400},
    {"tree": 30, "recent": 8, "key": 6, "proj": 4, "user": 4, "daily": 2, "ent": 300},
    {"tree": 20, "recent": 5, "key": 5, "proj": 3, "user": 3, "daily": 2, "ent": 220},
    {"tree": 12, "recent": 4, "key": 4, "proj": 2, "user": 2, "daily": 1, "ent": 160},
    {"tree": 8, "recent": 0, "key": 3, "proj": 2, "user": 0, "daily": 1, "ent": 120},
]


def _cut(text, limit):
    text = text.strip()
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def render_card(path, plan, use_user=True):
    path = os.path.abspath(path)
    name = os.path.basename(path.rstrip("\\/")) or path
    items = walk(path)
    brief = project_brief(path)
    keys = relevant_entries(memory_entries(path, "key"), path, items, plan["key"])
    proj = memory_entries(path, "project")
    user = memory_entries(path, "user") if use_user else []
    daily = memory_entries(path, "daily")
    docs = root_docs(path)
    cost = usage_line()

    left = [x for x in items if not x[1]]
    newest = max([x[2] for x in left], default=0)
    dir_count = len([x for x in items if x[1]])

    out = []
    out.append("# 交接卡 · {}".format(name))
    out.append("生成 {}　目录 {}　项目编号 {}".format(
        datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), path, project_id(path)))
    out.append("")
    out.append("> 把整段粘给任何 AI 当开场白。读完它就该知道：在帮谁、这项目是什么、"
               "定过什么、哪些坑别踩。")
    out.append("> 规矩：卡里写过的别再问；缺信息只问一次；标了坑的先避开再动手。")
    out.append("")

    out.append("## 一句话现状")
    facts = ["{} 个文件".format(count_files(items))]
    if newest:
        facts.append("最近改动 {}".format(
            datetime.datetime.fromtimestamp(newest).strftime("%m-%d %H:%M") + "（" + age_text(newest) + "）"))
    if daily:
        facts.append("今天在本项目记了 {} 条进展".format(len(daily)))
    if cost:
        facts.append("本机 AI 花费 " + cost)
    out.append("　·　".join(facts))
    out.append("")

    if brief:
        out.append("## 项目是什么")
        out.append(_cut(brief, plan["ent"] * 2))
        out.append("")
    elif items:
        tops = [os.path.basename(rel) for rel, is_dir, _m, _s in items
                if rel.count(os.sep) == 0 and is_dir and len(os.path.basename(rel)) >= 2]
        fallback = "（没有 README，按目录推断）共 {} 个文件、{} 个子目录".format(
            count_files(items), dir_count)
        if tops:
            fallback += "；主要有：" + "、".join(tops[:8])
        out.append("## 项目是什么")
        out.append(fallback)
        out.append("")

    if docs:
        out.append("## 根目录的说明文档")
        for doc_name, doc_title, doc_len in docs:
            out.append("- {}　{}（{} 字）".format(doc_name, doc_title or "无标题", doc_len))
        out.append("")

    if proj:
        out.append("## 最近在做什么")
        for e in proj[-plan["proj"]:]:
            out.append("- " + _cut(e, plan["ent"]))
        out.append("")

    if keys:
        out.append("## 已定下来的事实（别推翻，也别重复问）")
        for i, e in enumerate(keys[-plan["key"]:], 1):
            out.append("{}. {}".format(i, _cut(e, plan["ent"])))
        out.append("")

    if daily:
        out.append("## 今天刚发生")
        for e in daily[-plan["daily"]:]:
            out.append("- " + _cut(e, plan["ent"]))
        out.append("")

    out.append("## 目录")
    out.append("```")
    out.append(render_tree(items, plan["tree"]))
    out.append("```")
    out.append("")

    if plan["recent"]:
        recents = recent_files(items, plan["recent"])
        if recents:
            out.append("## 最近改过的文件")
            for rel, _d, mtime, size in recents:
                out.append("- {}　（{}）".format(
                    rel, datetime.datetime.fromtimestamp(mtime).strftime("%m-%d %H:%M")))
            out.append("")

    if user:
        out.append("## 这个人的长期偏好（照着来，别劝退）")
        for e in user[:plan["user"]]:
            out.append("- " + _cut(e, plan["ent"]))
        out.append("")

    out.append("## 这一轮要干的（由人补一句就够）")
    out.append("- 现在最想推进的：")
    out.append("- 不能碰的：")
    out.append("- 做完怎么算成：")
    return "\n".join(out).rstrip() + "\n"


def build_card(path, limit=6000, use_user=True):
    card = ""
    for plan in PLANS:
        card = render_card(path, plan, use_user=use_user)
        if len(card) <= limit:
            return card
    return card[:limit].rstrip() + "\n…（超长已截断）\n"


def default_dir():
    here = os.getcwd()
    return here if os.path.isdir(here) else os.path.expanduser("~")


# ---------------- 剪贴板 ----------------

def copy_to_clipboard(text):
    """Win32 剪贴板（UTF-16），进程退出后内容仍然在。"""
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        open_clip = user32.OpenClipboard
        open_clip.argtypes = [wintypes.HWND]
        user32.SetClipboardData.restype = wintypes.HANDLE
        user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        # 少了这行，64 位下句柄传给 GlobalUnlock 会 OverflowError
        kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalUnlock.restype = wintypes.BOOL

        buf = text.encode("utf-16-le") + b"\x00\x00"
        if not open_clip(None):
            return False
        try:
            user32.EmptyClipboard()
            handle = kernel32.GlobalAlloc(0x0002, len(buf))
            ptr = kernel32.GlobalLock(handle)
            ctypes.memmove(ptr, buf, len(buf))
            kernel32.GlobalUnlock(handle)
            ok = bool(user32.SetClipboardData(13, handle))
        finally:
            user32.CloseClipboard()
        return ok
    except Exception:
        return False


# ---------------- 自检 ----------------

def selftest():
    import shutil
    import tempfile

    fails = []
    total = [0]

    def check(name, ok):
        total[0] += 1
        print(("PASS  " if ok else "FAIL  ") + name)
        if not ok:
            fails.append(name)

    check("项目编号是 12 位十六进制", re.fullmatch(r"[0-9a-f]{12}", project_id("D:\\x")) is not None)
    check("记忆条目按 § 切开", parse_entries("a\n§\nb\n§\n") == ["a", "b"])
    check("空记忆返回空表", parse_entries("") == [])

    tmp = tempfile.mkdtemp(prefix="card_")
    try:
        os.makedirs(os.path.join(tmp, "sub"))
        with open(os.path.join(tmp, "README.md"), "w", encoding="utf-8") as f:
            f.write("# 测试项目\n\n这是个用来验证交接卡的项目。\n\n## 别的\n\n不该出现。\n")
        with open(os.path.join(tmp, "sub", "a.py"), "w", encoding="utf-8") as f:
            f.write("print(1)\n")
        with open(os.path.join(tmp, "缓存.log"), "w", encoding="utf-8") as f:
            f.write("x\n")
        os.makedirs(os.path.join(tmp, "__pycache__"))
        with open(os.path.join(tmp, "__pycache__", "junk.pyc"), "wb") as f:
            f.write(b"0")

        items = walk(tmp)
        rels = [x[0] for x in items]
        check("跳过 __pycache__", not any("__pycache__" in r for r in rels))
        check("认出子目录", any(os.path.join("sub", "a.py") == r for r in rels))
        check("README 摘要抓对", project_brief(tmp).startswith("这是个用来验证交接卡的项目"))
        check("摘要不吃后面的段落", "不该出现" not in project_brief(tmp))
        check("日志文件不进最近改动", all(not r.endswith(".log") for r, _d, _m, _s in recent_files(items, 5)))

        card = build_card(tmp, limit=6000)
        check("卡片有标题", card.startswith("# 交接卡 · "))
        check("卡片有目录段", "## 目录" in card)
        check("卡片有最近改动段", "## 最近改过的文件" in card)
        check("卡片有关键文档段", "## 根目录的说明文档" in card)
        check("卡片留下填空", "现在最想推进的" in card)
        check("卡片不超过上限", len(card) <= 6000)

        fake = ["[2026-01-01] 完全无关的另一件事", "[2026-01-02] sub 目录里的约定", "[2026-01-03] 又是废话"]
        picked = relevant_entries(fake, tmp, items, 5)
        check("只留项目相关记忆", any("sub" in e for e in picked) and not any("废话" in e for e in picked))
        check("全无关时不硬贴", relevant_entries(["无关甲", "无关乙"], tmp, items, 5) == [])

        tiny = build_card(tmp, limit=700)
        check("限长真的生效", len(tiny) <= 700 + 20)
        check("限长后仍有开头", tiny.startswith("# 交接卡 · "))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("—" * 30)
    if fails:
        print("自检失败 {} 项：{}".format(len(fails), "、".join(fails)))
        return 1
    print("自检全部通过（{} 项）".format(total[0]))
    return 0


# ---------------- 界面 ----------------

BG = "#14161b"
CARD = "#1c1f27"
LINE = "#2a2f3a"
FG = "#e8ecf3"
DIM = "#8b94a6"
ACCENT = "#4da3ff"
GOOD = "#3ddc84"


def sys_prompt_title():
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleTitleW("AI 交接卡")
    except Exception:
        pass


def main_gui(start_dir=None):
    import tkinter as tk
    from tkinter import filedialog

    sys_prompt_title()

    class App(tk.Tk):
        def __init__(self):
            super().__init__()
            self.title("AI 交接卡 · 粘给任何 AI 的开场白")
            self.geometry("1120x720")
            self.minsize(980, 620)
            self.configure(bg=BG)
            self.dir_var = tk.StringVar(value=start_dir or default_dir())
            self.limit_var = tk.StringVar(value="6000")
            self.user_var = tk.BooleanVar(value=True)
            self.card = ""
            self.build_ui()
            self.generate()

        def build_ui(self):
            head = tk.Frame(self, bg=BG, padx=28, pady=18)
            head.pack(fill="x")
            tk.Label(head, text="AI 交接卡", font=("Microsoft YaHei UI", 20, "bold"),
                     bg=BG, fg=FG).pack(anchor="w")
            tk.Label(head, text="扫一个目录 → 压成一段话 → 粘给任何 AI，它立刻接上活",
                     font=("Microsoft YaHei UI", 11), bg=BG, fg=DIM).pack(anchor="w", pady=(4, 0))

            bar = tk.Frame(self, bg=BG, padx=28)
            bar.pack(fill="x")
            tk.Label(bar, text="目录", font=("Microsoft YaHei UI", 11), bg=BG, fg=DIM).pack(side="left")
            entry = tk.Entry(bar, textvariable=self.dir_var, font=("Consolas", 11),
                             bg="#0d1015", fg=FG, insertbackground=FG, relief="flat", bd=0,
                             highlightthickness=1, highlightbackground=LINE, highlightcolor=ACCENT)
            entry.pack(side="left", fill="x", expand=True, padx=(8, 8), ipady=6)
            self.btn(bar, "选目录", self.pick_dir, primary=False).pack(side="left")
            self.btn(bar, "生成", self.generate).pack(side="left", padx=(8, 0))

            opts = tk.Frame(self, bg=BG, padx=28, pady=10)
            opts.pack(fill="x")
            tk.Checkbutton(opts, text="带上这个人的长期偏好", variable=self.user_var,
                           command=self.generate, font=("Microsoft YaHei UI", 10), bg=BG, fg=FG,
                           selectcolor="#0d1015", activebackground=BG, activeforeground=FG,
                           highlightthickness=0, bd=0).pack(side="left")
            tk.Label(opts, text="　字数上限", font=("Microsoft YaHei UI", 10), bg=BG, fg=DIM).pack(side="left")
            for val in ("3000", "6000", "10000"):
                tk.Radiobutton(opts, text=val, value=val, variable=self.limit_var,
                               command=self.generate, font=("Microsoft YaHei UI", 10),
                               bg=BG, fg=FG, selectcolor="#0d1015", activebackground=BG,
                               activeforeground=FG, highlightthickness=0, bd=0).pack(side="left", padx=4)
            self.count_label = tk.Label(opts, text="", font=("Microsoft YaHei UI", 10), bg=BG, fg=DIM)
            self.count_label.pack(side="right")

            body = tk.Frame(self, bg=CARD, padx=2, pady=2)
            body.pack(fill="both", expand=True, padx=28, pady=(4, 12))
            self.text = tk.Text(body, bg="#0f1217", fg=FG, insertbackground=FG, relief="flat",
                                bd=0, wrap="word", font=("Consolas", 11), padx=16, pady=14)
            self.text.pack(side="left", fill="both", expand=True)
            scroll = tk.Scrollbar(body, command=self.text.yview, bg=CARD, troughcolor=BG, bd=0)
            scroll.pack(side="right", fill="y")
            self.text.configure(yscrollcommand=scroll.set, state="disabled")

            foot = tk.Frame(self, bg=BG, padx=28)
            foot.pack(fill="x", pady=(0, 18))
            self.btn(foot, "复制整张卡", self.copy).pack(side="left")
            self.btn(foot, "存成 交接卡.md", self.save, primary=False).pack(side="left", padx=10)
            self.hint = tk.Label(foot, text="", font=("Microsoft YaHei UI", 10), bg=BG, fg=GOOD)
            self.hint.pack(side="left", padx=12)

        def btn(self, parent, text, cmd, primary=True):
            return tk.Button(parent, text=text, command=cmd,
                             font=("Microsoft YaHei UI", 11, "bold"),
                             bg=ACCENT if primary else CARD, fg="#0d1015" if primary else FG,
                             activebackground="#69b4ff" if primary else LINE,
                             activeforeground="#0d1015" if primary else FG,
                             relief="flat", bd=0, padx=16, pady=8, cursor="hand2")

        def pick_dir(self):
            chosen = filedialog.askdirectory(initialdir=self.dir_var.get() or os.getcwd())
            if chosen:
                self.dir_var.set(chosen)
                self.generate()

        def generate(self):
            path = self.dir_var.get().strip().strip('"')
            if not os.path.isdir(path):
                self.show_text("路径不存在：{}\n换成项目文件夹再点生成。".format(path))
                self.count_label.configure(text="")
                return
            try:
                limit = int(self.limit_var.get())
            except ValueError:
                limit = 6000
            self.card = build_card(path, limit=limit, use_user=self.user_var.get())
            self.show_text(self.card)
            self.count_label.configure(text="{} 字 / 上限 {}".format(len(self.card), limit))
            self.hint.configure(text="")

        def show_text(self, body):
            self.text.configure(state="normal")
            self.text.delete("1.0", "end")
            self.text.insert("1.0", body)
            self.text.configure(state="disabled")
            self.text.see("1.0")

        def copy(self):
            if not self.card:
                return
            if copy_to_clipboard(self.card):
                self.hint.configure(text="已复制，去粘给 AI 吧", fg=GOOD)
            else:
                self.clipboard_clear()
                self.clipboard_append(self.card)
                self.hint.configure(text="已放进剪贴板（程序别关，关了会丢）", fg=GOOD)

        def save(self):
            if not self.card:
                return
            path = self.dir_var.get().strip().strip('"')
            target = os.path.join(path, "交接卡.md")
            try:
                with open(target, "w", encoding="utf-8") as f:
                    f.write(self.card)
                self.hint.configure(text="已存 {}".format(target), fg=GOOD)
            except OSError as exc:
                self.hint.configure(text="存不了：{}".format(exc), fg="#ff6b6b")

    App().mainloop()
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    if "--build" in sys.argv:
        idx = sys.argv.index("--build")
        target = sys.argv[idx + 1] if len(sys.argv) > idx + 1 else default_dir()
        card = build_card(target)
        print(card)
        if "--save" in sys.argv:
            out = os.path.join(os.path.abspath(target), "交接卡.md")
            with open(out, "w", encoding="utf-8") as f:
                f.write(card)
            print("已存 {}".format(out), file=sys.stderr)
        sys.exit(0)
    sys.exit(main_gui())
