"""리즈 편집 스튜디오 창.

탭 1 [새 편집]: 영상 → 프리미어 편집 패키지
탭 2 [자막 고치고 다시 만들기]: 자막편집.txt를 고친 패키지 폴더 → 자막 그림·XML 다시 만들기
"""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import __version__
from .config import ROOT, save_settings, settings

BG, PANEL, FG, SUB, ACCENT = "#16181d", "#1f232b", "#f2f4f8", "#9aa3b2", "#ff5a36"
FORMATS = [("자동 (세로·90초 이하면 쇼츠)", "auto"), ("쇼츠 (세로 1080×1920)", "short"), ("롱폼 (가로 1920×1080)", "long")]
MODELS = [("추천: 정확+빠름 (turbo)", "large-v3-turbo"), ("가장 정확 (large-v3, 느림)", "large-v3"),
          ("보통 (medium)", "medium"), ("빠름 (small)", "small")]


def _open(path: str) -> None:
    try:
        if sys.platform == "win32":
            os.startfile(path)  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except OSError:
        pass


class App:
    def __init__(self, root: tk.Tk, files: list[str]):
        self.root = root
        self.st = settings()
        self.proc: subprocess.Popen | None = None
        self.q: queue.Queue = queue.Queue()
        self.last_pkg = ""
        self.began = 0.0
        root.title(f"리즈 편집 스튜디오 v{__version__} — 프리미어 편집 패키지")
        root.configure(bg=BG)
        root.geometry("900x820")
        try:
            root.iconbitmap(os.path.join(ROOT, "shortform", "assets", "app_v2.ico"))
        except tk.TclError:
            pass
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", background=BG, foreground=FG, fieldbackground=PANEL, font=("Malgun Gothic", 10))
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=PANEL, foreground=SUB, padding=(16, 8))
        style.map("TNotebook.Tab", background=[("selected", ACCENT)], foreground=[("selected", "#ffffff")])
        style.configure("TCombobox", fieldbackground=PANEL, background=PANEL, foreground=FG, arrowcolor=FG)
        style.map("TCombobox", fieldbackground=[("readonly", PANEL)], foreground=[("readonly", FG)],
                  selectbackground=[("readonly", PANEL)], selectforeground=[("readonly", FG)])
        root.option_add("*TCombobox*Listbox.background", PANEL)
        root.option_add("*TCombobox*Listbox.foreground", FG)
        style.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=PANEL)

        self.nb = ttk.Notebook(root)
        self.nb.pack(fill="x", padx=14, pady=(12, 6))
        self.tab_make = tk.Frame(self.nb, bg=BG)
        self.tab_fix = tk.Frame(self.nb, bg=BG)
        self.nb.add(self.tab_make, text="  새 편집  ")
        self.nb.add(self.tab_fix, text="  자막 고치고 다시 만들기  ")
        self._build_make(files)
        self._build_fix()

        bar = tk.Frame(root, bg=BG)
        bar.pack(fill="x", padx=14, pady=4)
        self.go = tk.Button(bar, text="시작", command=self._start, bg=ACCENT, fg="white", relief="flat",
                            font=("Malgun Gothic", 12, "bold"), padx=26, pady=6, activebackground="#ff7a5c")
        self.go.pack(side="left")
        self.stop_btn = tk.Button(bar, text="멈춤", command=self._stop, bg=PANEL, fg=FG, relief="flat",
                                  padx=14, pady=6, state="disabled")
        self.stop_btn.pack(side="left", padx=8)
        self.open_btn = tk.Button(bar, text="결과 폴더 열기", command=lambda: _open(self.last_pkg), bg=PANEL,
                                  fg=FG, relief="flat", padx=14, pady=6, state="disabled")
        self.open_btn.pack(side="left")
        self.status = tk.Label(bar, text="", bg=BG, fg=SUB)
        self.status.pack(side="right")
        self.bar = ttk.Progressbar(root, maximum=1000, style="Horizontal.TProgressbar")
        self.bar.pack(fill="x", padx=14, pady=(2, 6))
        self.log = tk.Text(root, bg=PANEL, fg=FG, insertbackground=FG, relief="flat", wrap="word",
                           font=("Malgun Gothic", 9), height=18)
        self.log.pack(fill="both", expand=True, padx=14, pady=(0, 12))
        self._say("영상을 고르고 [시작]을 누르면, 프리미어에서 바로 여는 편집 패키지를 만들어요.\n"
                  "결과 폴더의 '프리미어_사용법.txt'와 '검수표.txt'를 먼저 보세요.\n")
        root.after(100, self._pump)

    # ------------------------------------------------------------ 화면

    def _label(self, parent, text, sub=""):
        f = tk.Frame(parent, bg=BG)
        f.pack(fill="x", pady=(10, 2))
        tk.Label(f, text=text, bg=BG, fg=FG, font=("Malgun Gothic", 10, "bold")).pack(side="left")
        if sub:
            tk.Label(f, text="  " + sub, bg=BG, fg=SUB).pack(side="left")

    def _build_make(self, files):
        p = tk.Frame(self.tab_make, bg=BG)
        p.pack(fill="x", padx=10, pady=6)
        self._label(p, "영상", "컷편집한 영상 (여러 개면 순서대로 이어 붙여요. 길이는 바꾸지 않아요)")
        row = tk.Frame(p, bg=BG)
        row.pack(fill="x")
        self.files = tk.Listbox(row, height=4, bg=PANEL, fg=FG, relief="flat", selectbackground=ACCENT)
        self.files.pack(side="left", fill="x", expand=True)
        btns = tk.Frame(row, bg=BG)
        btns.pack(side="left", padx=6)
        for text, cmd in (("추가", self._add), ("빼기", self._remove), ("비우기", lambda: self.files.delete(0, "end"))):
            tk.Button(btns, text=text, command=cmd, bg=PANEL, fg=FG, relief="flat", width=8).pack(pady=1)
        for f in files:
            self.files.insert("end", f)

        grid = tk.Frame(p, bg=BG)
        grid.pack(fill="x", pady=(8, 0))
        tk.Label(grid, text="형식", bg=BG, fg=FG).grid(row=0, column=0, sticky="w")
        self.fmt = ttk.Combobox(grid, values=[a for a, _ in FORMATS], state="readonly", width=30)
        self.fmt.current(next((i for i, (_, v) in enumerate(FORMATS) if v == self.st["format"]), 0))
        self.fmt.grid(row=0, column=1, sticky="w", padx=8)
        tk.Label(grid, text="음성 인식", bg=BG, fg=FG).grid(row=0, column=2, sticky="w", padx=(16, 0))
        self.model = ttk.Combobox(grid, values=[a for a, _ in MODELS], state="readonly", width=22)
        self.model.current(next((i for i, (_, v) in enumerate(MODELS) if v == self.st["model"]), 0))
        self.model.grid(row=0, column=3, sticky="w", padx=8)

        self._label(p, "출연자", "이름=크리에이터 (흰 자막) / 그 외는 노란 자막. 쉼표로 구분")
        self.cast = tk.Entry(p, bg=PANEL, fg=FG, insertbackground=FG, relief="flat")
        self.cast.insert(0, self.st["cast"])
        self.cast.pack(fill="x", ipady=4)
        self._label(p, "영상 설명", "누가 무엇을 하는 영상인지 (비워도 돼요)")
        self.context = tk.Text(p, height=3, bg=PANEL, fg=FG, insertbackground=FG, relief="flat", wrap="word")
        self.context.insert("1.0", self.st["context"])
        self.context.pack(fill="x")

        opts = tk.Frame(p, bg=BG)
        opts.pack(fill="x", pady=(10, 0))
        self.v_ai = tk.BooleanVar(value=self.st["ai"] == "yes")
        self.v_sfx = tk.BooleanVar(value=self.st["sfx"] == "yes")
        self.v_bgm = tk.BooleanVar(value=self.st["bgm"] == "yes")
        self.v_prev = tk.BooleanVar(value=self.st["preview"] == "yes")
        for text, var in (("AI 기획 (Claude)", self.v_ai), ("효과음", self.v_sfx), ("배경음악", self.v_bgm),
                          ("미리보기 영상", self.v_prev)):
            tk.Checkbutton(opts, text=text, variable=var, bg=BG, fg=FG, selectcolor=PANEL,
                           activebackground=BG, activeforeground=FG).pack(side="left", padx=(0, 14))

        out = tk.Frame(p, bg=BG)
        out.pack(fill="x", pady=(8, 0))
        tk.Label(out, text="저장 폴더", bg=BG, fg=FG).pack(side="left")
        self.output = tk.Entry(out, bg=PANEL, fg=FG, insertbackground=FG, relief="flat")
        self.output.insert(0, self.st["output"])
        self.output.pack(side="left", fill="x", expand=True, padx=8, ipady=3)
        tk.Button(out, text="고르기", command=self._pick_out, bg=PANEL, fg=FG, relief="flat").pack(side="left")
        tk.Label(p, text="(비우면 영상이 있는 폴더에 '영상이름_프리미어' 폴더로 만들어요)", bg=BG, fg=SUB).pack(anchor="w")

    def _build_fix(self):
        p = tk.Frame(self.tab_fix, bg=BG)
        p.pack(fill="x", padx=10, pady=6)
        tk.Label(p, justify="left", bg=BG, fg=SUB, text=(
            "1. 결과 폴더의 '자막편집.txt'를 메모장으로 열어 고치고 저장\n"
            "   (오타·화자 이름·빨간 강조 '말!'·괄호/펀치 자막·제목 박스 문구·시간)\n"
            "2. 아래에서 그 '..._프리미어' 폴더를 고르고 [시작]\n"
            "3. 프리미어에서 새 XML을 다시 가져오기 (자막을 확정한 뒤 마무리 작업하는 순서가 좋아요)"
        )).pack(anchor="w", pady=(6, 8))
        row = tk.Frame(p, bg=BG)
        row.pack(fill="x")
        self.pkg = tk.Entry(row, bg=PANEL, fg=FG, insertbackground=FG, relief="flat")
        self.pkg.pack(side="left", fill="x", expand=True, ipady=4)
        tk.Button(row, text="폴더 고르기", command=self._pick_pkg, bg=PANEL, fg=FG, relief="flat").pack(side="left", padx=6)
        tk.Button(row, text="자막편집.txt 열기", command=self._open_caption, bg=PANEL, fg=FG,
                  relief="flat").pack(side="left")
        self.v_prev2 = tk.BooleanVar(value=self.st["preview"] == "yes")
        tk.Checkbutton(p, text="미리보기 영상도 다시 만들기", variable=self.v_prev2, bg=BG, fg=FG, selectcolor=PANEL,
                       activebackground=BG, activeforeground=FG).pack(anchor="w", pady=8)

    # ------------------------------------------------------------ 동작

    def _add(self):
        paths = filedialog.askopenfilenames(title="영상 고르기", filetypes=[
            ("영상", "*.mp4 *.mov *.m4v *.mkv *.avi *.MP4 *.MOV"), ("모든 파일", "*.*")])
        for f in paths:
            self.files.insert("end", f)

    def _remove(self):
        for i in reversed(self.files.curselection()):
            self.files.delete(i)

    def _pick_out(self):
        d = filedialog.askdirectory(title="저장 폴더")
        if d:
            self.output.delete(0, "end")
            self.output.insert(0, d)

    def _pick_pkg(self):
        d = filedialog.askdirectory(title="'..._프리미어' 폴더 고르기")
        if d:
            self.pkg.delete(0, "end")
            self.pkg.insert(0, d)

    def _open_caption(self):
        path = os.path.join(self.pkg.get().strip(), "자막편집.txt")
        if os.path.exists(path):
            _open(path)
        else:
            messagebox.showinfo("자막편집.txt", "먼저 '..._프리미어' 폴더를 골라 주세요.")

    def _say(self, text: str):
        self.log.insert("end", text + ("" if text.endswith("\n") else "\n"))
        self.log.see("end")

    def _start(self):
        if self.proc:
            return
        py = sys.executable.replace("pythonw.exe", "python.exe")
        if self.nb.index("current") == 0:
            files = list(self.files.get(0, "end"))
            if not files:
                messagebox.showinfo("영상", "영상을 먼저 추가해 주세요.")
                return
            fmt = FORMATS[self.fmt.current()][1]
            model = MODELS[self.model.current()][1]
            values = {"format": fmt, "model": model, "cast": self.cast.get().strip(),
                      "context": " ".join(self.context.get("1.0", "end").split()),
                      "ai": "yes" if self.v_ai.get() else "no", "sfx": "yes" if self.v_sfx.get() else "no",
                      "bgm": "yes" if self.v_bgm.get() else "no", "preview": "yes" if self.v_prev.get() else "no",
                      "output": self.output.get().strip()}
            try:
                save_settings(values)
            except OSError:
                pass
            cmd = [py, "-m", "studio", "make", *files, "--format", fmt, "--model", model,
                   "--cast", values["cast"], "--context", values["context"], "--output", values["output"]]
            for key, flag in (("ai", "--no-ai"), ("sfx", "--no-sfx"), ("bgm", "--no-bgm"), ("preview", "--no-preview")):
                if values[key] == "no":
                    cmd.append(flag)
        else:
            folder = self.pkg.get().strip()
            if not os.path.isdir(folder):
                messagebox.showinfo("폴더", "'..._프리미어' 폴더를 골라 주세요.")
                return
            cmd = [py, "-m", "studio", "rebuild", folder]
            if not self.v_prev2.get():
                cmd.append("--no-preview")
        env = dict(os.environ, SHORTFORM_GUI="1", PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        self.log.delete("1.0", "end")
        self.bar["value"] = 0
        self.began = time.time()
        self.proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, encoding="utf-8", errors="replace",
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.go.config(state="disabled")
        self.stop_btn.config(state="normal")
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self.q.put(line.rstrip("\n"))
        self.q.put(("__done__", self.proc.wait()))

    def _stop(self):
        if self.proc:
            self.proc.kill()
            self._say("\n[멈춤] 다시 [시작]을 누르면 음성 인식 결과는 이어서 써요.")

    def _pump(self):
        try:
            while True:
                item = self.q.get_nowait()
                if isinstance(item, tuple):
                    code = item[1]
                    self.proc = None
                    self.go.config(state="normal")
                    self.stop_btn.config(state="disabled")
                    self.status.config(text="완료" if code == 0 else "실패 — 위 메시지를 캡처해서 보내 주세요")
                    if code == 0:
                        self.bar["value"] = 1000
                        if self.last_pkg:
                            self.open_btn.config(state="normal")
                            self.pkg.delete(0, "end")
                            self.pkg.insert(0, self.last_pkg)
                    continue
                line = item
                if line.startswith("@@PROGRESS@@"):
                    parts = line.split(" ", 2)
                    try:
                        v = float(parts[1])
                    except (IndexError, ValueError):
                        continue
                    self.bar["value"] = v * 1000
                    el = time.time() - self.began
                    eta = el / v - el if v > 0.03 else 0
                    label = parts[2] if len(parts) > 2 else ""
                    self.status.config(text=f"{v * 100:.0f}% {label}" + (f" · 남은 약 {eta / 60:.0f}분" if eta > 60 else ""))
                    continue
                if line.startswith("완료 (") and ": " in line:
                    self.last_pkg = line.split(": ", 1)[1].strip()
                self._say(line)
        except queue.Empty:
            pass
        self.root.after(100, self._pump)


def main(files: list[str] | None = None) -> None:
    root = tk.Tk()
    files = files if files is not None else [a for a in sys.argv[1:] if os.path.isfile(a)]
    App(root, files)
    root.mainloop()


if __name__ == "__main__":
    main()
