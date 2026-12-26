# -*- coding: utf-8 -*-
"""MatogeDerive GUI —— 派生包转换器（任意源 → 更小的目标分辨率）。

选择源包目录与输出目录，指定目标长边像素，后台执行
`sync_pack_resolution.sync()`，结果区显示统计与日志，可一键打开输出目录。

依赖：Python 3.10+ 标准库 tkinter + Pillow（与本目录 sync_pack_resolution.py 同版本）。
"""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
import traceback
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from paths import ROOT  # noqa: E402 — 包化后的根锚点

HERE = ROOT
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import core.sync_pack_resolution as spr  # noqa: E402

DEFAULT_SOURCE = Path(
    r"D:\mc\光影开发\03_材质工作区\发布\1.20.1\Matoge_Hibiki 1024x Pre-alpha（Dev）1.2"
)


class DeriveApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("MatogeDerive · 派生包转换器")
        self.geometry("900x640")
        self.minsize(820, 560)

        self.var_source = tk.StringVar(value=str(DEFAULT_SOURCE) if DEFAULT_SOURCE.is_dir() else "")
        self.var_dest = tk.StringVar(value="")
        self.var_target = tk.StringVar(value="")
        self.var_brand = tk.StringVar(value="Matoge_Hibiki")
        self.var_version = tk.StringVar(value="1.2")
        self.var_range = tk.StringVar(value="1.14-26.3")
        self.var_pack_format = tk.StringVar(value="15")
        self.var_min_format = tk.StringVar(value="65")
        self.var_max_format = tk.StringVar(value="97")
        self.var_force = tk.BooleanVar(value=False)
        self.var_prune = tk.BooleanVar(value=False)
        self.var_source_info = tk.StringVar(value="未识别")
        self.var_status = tk.StringVar(value="就绪")

        self.source_resolution = 0
        self.queue: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None

        self._build()
        if self.var_source.get():
            self.after(120, self.detect_source)
        self.after(120, self._poll_queue)

    # ---------------------------------------------------------------- UI
    def _build(self) -> None:
        pad = {"padx": 8, "pady": 4}
        root = ttk.Frame(self)
        root.pack(fill="both", expand=True, **pad)

        src = ttk.LabelFrame(root, text="1. 源地址（母包，任意分辨率）")
        src.pack(fill="x", **pad)
        row = ttk.Frame(src)
        row.pack(fill="x", padx=8, pady=6)
        ttk.Entry(row, textvariable=self.var_source).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="浏览…", command=self.pick_source, width=8).pack(side="left", padx=4)
        ttk.Button(row, text="识别", command=self.detect_source, width=6).pack(side="left")
        ttk.Label(src, textvariable=self.var_source_info, foreground="#0a5").pack(anchor="w", padx=10, pady=(0, 6))

        dst = ttk.LabelFrame(root, text="2. 子包输出地址")
        dst.pack(fill="x", **pad)
        drow = ttk.Frame(dst)
        drow.pack(fill="x", padx=8, pady=6)
        ttk.Entry(drow, textvariable=self.var_dest).pack(side="left", fill="x", expand=True)
        ttk.Button(drow, text="浏览…", command=self.pick_dest, width=8).pack(side="left", padx=4)
        ttk.Button(drow, text="按目标命名", command=self.autofill_dest, width=11).pack(side="left")

        tgt = ttk.LabelFrame(root, text="3. 目标分辨率（长边像素，必须小于源）")
        tgt.pack(fill="x", **pad)
        trow = ttk.Frame(tgt)
        trow.pack(fill="x", padx=8, pady=6)
        self.entry_target = ttk.Entry(trow, textvariable=self.var_target, width=10)
        self.entry_target.pack(side="left")
        ttk.Label(trow, text="px").pack(side="left", padx=(4, 12))
        for label, div in (("源 1/2", 2), ("源 1/4", 4), ("源 1/8", 8), ("源 1/16", 16)):
            ttk.Button(trow, text=label, width=7, command=lambda d=div: self.preset(d)).pack(side="left", padx=2)
        ttk.Label(tgt, text="非 2 的幂档位（如 1024→384）属实验档：数据通道仍保证，锐度会有轻微差异。",
                  foreground="#888").pack(anchor="w", padx=10, pady=(0, 6))

        adv = ttk.LabelFrame(root, text="4. 元数据与选项")
        adv.pack(fill="x", **pad)
        grid = ttk.Frame(adv)
        grid.pack(fill="x", padx=8, pady=6)
        for idx, (label, var, width) in enumerate(
            (
                ("品牌", self.var_brand, 18),
                ("版本", self.var_version, 8),
                ("支持范围", self.var_range, 12),
                ("pack_format", self.var_pack_format, 5),
                ("min_format", self.var_min_format, 5),
                ("max_format", self.var_max_format, 5),
            )
        ):
            ttk.Label(grid, text=label).grid(row=0, column=idx * 2, sticky="e", padx=(6, 2))
            ttk.Entry(grid, textvariable=var, width=width).grid(row=0, column=idx * 2 + 1, sticky="w")
        ttk.Checkbutton(adv, text="强制重建（忽略清单哈希，修复历史污染用）", variable=self.var_force).pack(anchor="w", padx=10)
        ttk.Checkbutton(adv, text="删除源中已不存在的旧文件（--prune，默认不删）", variable=self.var_prune).pack(anchor="w", padx=10, pady=(0, 6))

        bar = ttk.Frame(root)
        bar.pack(fill="x", **pad)
        self.btn_run = ttk.Button(bar, text="开始派生", command=self.run)
        self.btn_run.pack(side="left")
        self.btn_open = ttk.Button(bar, text="打开输出目录", command=self.open_dest, state="disabled")
        self.btn_open.pack(side="left", padx=6)
        ttk.Label(bar, textvariable=self.var_status).pack(side="left", padx=10)

        self.progress = ttk.Progressbar(root, mode="determinate", maximum=100)
        self.progress.pack(fill="x", padx=8)

        box = ttk.LabelFrame(root, text="结果")
        box.pack(fill="both", expand=True, **pad)
        self.log = ScrolledText(box, height=14, wrap="word")
        self.log.pack(fill="both", expand=True, padx=6, pady=6)
        self.log.configure(state="disabled")

    # ------------------------------------------------------------ actions
    def pick_source(self) -> None:
        path = filedialog.askdirectory(title="选择源包目录（母包）", initialdir=self._safe_dir(self.var_source.get()))
        if path:
            self.var_source.set(path)
            self.detect_source()

    def pick_dest(self) -> None:
        path = filedialog.askdirectory(title="选择子包输出目录", initialdir=self._safe_dir(self.var_dest.get() or self.var_source.get()))
        if path:
            self.var_dest.set(path)

    def _safe_dir(self, text: str) -> str:
        try:
            p = Path(text)
            if p.is_dir():
                return str(p)
            if p.parent.is_dir():
                return str(p.parent)
        except Exception:
            pass
        return str(Path.home())

    def detect_source(self) -> None:
        text = self.var_source.get().strip()
        if not text:
            self.var_source_info.set("请选择源包目录")
            return
        pack = Path(text)
        if not pack.is_dir():
            self.var_source_info.set("源目录不存在")
            return
        self.var_status.set("正在识别源分辨率…")
        self.update_idletasks()

        def work() -> None:
            try:
                res = spr.detect_source_resolution(pack)
                count = sum(1 for _ in spr.iter_pack_files(pack))
                self.queue.put(("detected", (res, count)))
            except Exception as exc:  # noqa: BLE001
                self.queue.put(("error", f"识别失败：{exc}"))

        threading.Thread(target=work, daemon=True).start()

    def preset(self, divisor: int) -> None:
        if not self.source_resolution:
            messagebox.showinfo("提示", "请先识别源包分辨率")
            return
        value = max(spr.MIN_TARGET, self.source_resolution // divisor)
        self.var_target.set(str(value))
        self.autofill_dest()

    def autofill_dest(self) -> None:
        src_text = self.var_source.get().strip()
        try:
            target = int(self.var_target.get())
        except ValueError:
            return
        if not src_text:
            return
        src = Path(src_text)
        if not src.is_dir():
            return
        self.var_dest.set(str(spr.default_destination(src, target)))

    # -------------------------------------------------------------- run
    def run(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        src_text = self.var_source.get().strip()
        if not src_text or not Path(src_text).is_dir():
            messagebox.showerror("源地址无效", "请选择存在的源包目录")
            return
        try:
            target = int(self.var_target.get())
        except ValueError:
            messagebox.showerror("目标无效", "目标分辨率必须是整数像素")
            return
        if target < spr.MIN_TARGET:
            messagebox.showerror("目标过小", f"目标不得低于 {spr.MIN_TARGET}px")
            return
        if self.source_resolution and target >= self.source_resolution:
            messagebox.showerror(
                "不会缩小",
                f"目标 {target}px 不小于源分辨率 {self.source_resolution}px。\n本工具不做放大，请选更小的目标。",
            )
            return
        dest_text = self.var_dest.get().strip()
        dest = Path(dest_text) if dest_text else None
        if dest and dest.exists() and dest.resolve() == Path(src_text).resolve():
            messagebox.showerror("输出地址冲突", "输出目录不能与源目录相同")
            return
        try:
            int(self.var_pack_format.get())
            int(self.var_min_format.get())
            int(self.var_max_format.get())
        except ValueError:
            messagebox.showerror("格式参数无效", "pack_format / min_format / max_format 必须是整数")
            return

        self.btn_run.configure(state="disabled")
        self.btn_open.configure(state="disabled")
        self.progress.configure(value=0)
        self.var_status.set("派生中…")
        self._clear_log()

        params = dict(
            source=Path(src_text),
            destination=dest,
            max_size=target,
            manifest_path=None,
            brand=self.var_brand.get().strip() or "Matoge_Hibiki",
            version=self.var_version.get().strip() or "1.0",
            version_range=self.var_range.get().strip() or "1.14-26.3",
            pack_format=int(self.var_pack_format.get()),
            min_format=int(self.var_min_format.get()),
            max_format=int(self.var_max_format.get()),
            prune=self.var_prune.get(),
            force=self.var_force.get(),
            progress=lambda i, t, rel, new: self.queue.put(("progress", (i, t, rel, new))),
        )

        def work() -> None:
            try:
                stats = spr.sync(**params)
                self.queue.put(("done", stats))
            except SystemExit as exc:
                self.queue.put(("error", str(exc)))
            except Exception:  # noqa: BLE001
                self.queue.put(("error", traceback.format_exc()))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    # ------------------------------------------------------------ queue
    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "detected":
                    res, count = payload
                    self.source_resolution = res
                    if res:
                        self.var_source_info.set(f"源分辨率 {res}px · 文件 {count} 个 · 可用目标 < {res}px")
                        if not self.var_target.get():
                            self.var_target.set(str(max(spr.MIN_TARGET, res // 2)))
                            self.autofill_dest()
                        self.var_status.set("就绪")
                    else:
                        self.var_source_info.set(f"未在包内找到可缩放贴图（文件 {count} 个）")
                        self.var_status.set("就绪")
                elif kind == "progress":
                    index, total, rel, new = payload
                    self.progress.configure(value=index / max(total, 1) * 100)
                    self.var_status.set(f"[{index}/{total}] 新/改 {new} · {rel}")
                elif kind == "done":
                    self.on_done(payload)
                elif kind == "error":
                    self.on_error(payload)
        except queue.Empty:
            pass
        self.after(120, self._poll_queue)

    def on_done(self, stats: dict) -> None:
        self.progress.configure(value=100)
        self.btn_run.configure(state="normal")
        self.btn_open.configure(state="normal")
        self.var_status.set(f"完成：新/改 {stats['new_changed']} 个")
        suspects = stats.get("suspect_animation") or []
        lines = [
            f"源            {stats['source']}  ({stats['source_resolution']}px)",
            f"输出          {stats['destination']}  ({stats['target']}px, 缩放比 {stats['scale_ratio']})",
            f"新/改/删      {stats['new_changed']} / 0 / {stats['pruned']}",
            f"重采样 PNG    {stats['resized_png']}",
            f"功能型原样    {stats['preserved_png']}",
            f"非 PNG 复制   {stats['copied_non_png']}",
            f"未变化        {stats['unchanged']}",
            f"已达目标未缩  {stats['skipped_already_small']}",
            f"同步后缺失    {len(stats['missing_after_sync'])}",
            f"源中已无      {len(stats['absent_in_source'])}" + ("（已删除）" if stats["pruned"] else "（未删除）"),
            f"可疑动画竖条  {len(suspects)}（未缩放，需人工判定）",
            f"清单          {stats['manifest']}",
        ]
        if stats.get("oversized"):
            lines.append(f"超限贴图      {len(stats['oversized'])} 张（见控制台）")
        self._log("\n".join(lines))
        for item in suspects[:10]:
            self._log(f"  · {item}")

    def on_error(self, message: str) -> None:
        self.btn_run.configure(state="normal")
        self.var_status.set("失败")
        self.progress.configure(value=0)
        self._log("执行失败：\n" + message)
        messagebox.showerror("派生失败", message.splitlines()[0][:300])

    # ------------------------------------------------------------ misc
    def _log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def open_dest(self) -> None:
        text = self.var_dest.get().strip()
        if not text or not Path(text).is_dir():
            messagebox.showinfo("提示", "输出目录还不存在")
            return
        try:
            os.startfile(text)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            messagebox.showinfo("输出目录", text)


if __name__ == "__main__":
    app = DeriveApp()
    app.mainloop()
