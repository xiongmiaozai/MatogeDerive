"""运行期诊断：崩溃兜底、Qt 消息捕获、操作审计、诊断包导出。

为什么要集中在一个模块：本软件用 `pythonw.exe` 双击启动，**没有控制台**。
主线程或槽函数里抛出未捕获异常时，默认只是往 stderr 写一行——而 stderr 无处可去，
用户看到的现象就是「点了没反应」或者窗口直接消失，事后无法定位。

这里兜住四件事：
1. `sys.excepthook` / `threading.excepthook` → 写 `logs/crash_*.log`（完整 traceback + 当时的界面上下文）
2. `qInstallMessageHandler` → Qt 自己的警告（样式表写错、paint 报错、信号连接失败）也进同一个日志
3. `audit()` → `logs/audit.jsonl`，一行一条操作，可 grep、可复现操作序列
4. `build_report()` → 一键诊断包（环境 + 配置 + 最近日志 + 目录树），用户贴给 AI 就能定位

只写文件、不弹持久窗口；是否弹窗由调用方决定（见 `install(..., on_crash=)`）。
"""
from __future__ import annotations

import json
import os
import platform
import sys
import threading
import time
import traceback
from pathlib import Path
if __package__ in (None, ""):  # 直接以脚本方式跑（python core/xxx.py）时先把根补进 sys.path
    import sys as _sys0
    from pathlib import Path as _p0
    _sys0.path.insert(0, str(_p0(__file__).resolve().parent.parent))

from paths import ROOT  # noqa: E402  包化后统一用根锚点

HERE = ROOT
LOG_DIR = HERE / "logs"
CRASH_GLOB = "crash_*.log"
AUDIT_NAME = "audit.jsonl"     # 相对 LOG_DIR，用时再拼（LOG_DIR 可被重定向）

_lock = threading.Lock()
_context_provider = None


def _ensure_dir() -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass


def python_env() -> dict:
    """诊断包里最常被问到的环境信息。"""
    info = {
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "platform": platform.platform(),
        "machine": platform.machine(),
    }
    try:
        import PySide6

        info["pyside6"] = PySide6.__version__
    except Exception:
        info["pyside6"] = "未安装"
    try:
        import PIL

        info["pillow"] = PIL.__version__
    except Exception:
        info["pillow"] = "未安装"
    try:
        from PySide6.QtCore import qVersion

        info["qt"] = qVersion()
    except Exception:
        pass
    return info


def audit(op: str, **fields) -> None:
    """追加一条操作记录。任何异常都不能影响主流程，所以整体吞掉。"""
    _ensure_dir()
    record = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "op": op}
    for key, value in fields.items():
        try:
            json.dumps(value, ensure_ascii=False)
            record[key] = value
        except (TypeError, ValueError):
            record[key] = str(value)
    try:
        with _lock:
            with (LOG_DIR / AUDIT_NAME).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _context() -> str:
    """当前界面状态：没有它，崩溃日志只有堆栈，看不出用户当时在干什么。"""
    if _context_provider is None:
        return ""
    try:
        data = _context_provider()
    except Exception as exc:  # 上下文取失败不能连累崩溃处理
        return f"（上下文获取失败：{exc}）"
    if not data:
        return ""
    if isinstance(data, str):
        return data
    try:
        return json.dumps(data, ensure_ascii=False, indent=1, default=str)
    except Exception:
        return str(data)


def _recent_log_lines(limit: int = 80) -> str:
    """最近一份派生日志的尾部：报错往往发生在上一次派生的余波里。"""
    if not LOG_DIR.is_dir():
        return ""
    files = sorted((p for p in LOG_DIR.glob("*.txt") if p.is_file()),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return ""
    try:
        lines = files[0].read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return f"（{files[0].name}，最后 {min(limit, len(lines))} 行）\n" + "\n".join(lines[-limit:])


def write_crash(exc_type, exc_value, exc_tb, source: str = "") -> Path | None:
    """把一次异常写成崩溃日志，返回文件路径。"""
    _ensure_dir()
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = LOG_DIR / f"crash_{stamp}.log"
    body = [
        f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"来源：{source or '未标注'}",
        f"异常：{exc_type.__name__ if exc_type else '?'}: {exc_value}",
        "",
        "--- 环境 ---",
        json.dumps(python_env(), ensure_ascii=False, indent=1),
        "",
        "--- 界面上下文 ---",
        _context() or "（无）",
        "",
        "--- traceback ---",
        "".join(traceback.format_exception(exc_type, exc_value, exc_tb)),
        "",
        "--- 最近日志 ---",
        _recent_log_lines() or "（无）",
    ]
    try:
        path.write_text("\n".join(body), encoding="utf-8")
        return path
    except OSError:
        return None


def _excepthook(exc_type, exc_value, exc_tb) -> None:
    path = write_crash(exc_type, exc_value, exc_tb, "主线程")
    try:
        sys.__excepthook__(exc_type, exc_value, exc_tb)
    except Exception:
        pass
    _notify(exc_type, exc_value, path)


def _thread_excepthook(args) -> None:
    if args.exc_type is SystemExit:
        return
    path = write_crash(args.exc_type, args.exc_value, args.exc_traceback,
                       f"线程 {getattr(args.thread, 'name', '?')}")
    _notify(args.exc_type, args.exc_value, path)


def _notify(exc_type, exc_value, path: Path | None) -> None:
    """崩溃提示由调用方注入（GUI 弹窗）；没有注入就只留日志。"""
    if _on_crash is None:
        return
    try:
        _on_crash(exc_type, exc_value, path)
    except Exception:
        pass


def _qt_handler(mode, context, message) -> None:
    """Qt 自己的警告：样式表解析失败、paint 里抛异常、连接不存在的信号全在这里。"""
    levels = {0: "DEBUG", 1: "INFO", 2: "WARN", 3: "ERR", 4: "FATAL"}
    level = levels.get(int(mode), str(mode))
    if level in ("DEBUG", "INFO"):
        return  # 只留可能指向问题的
    _ensure_dir()
    line = f"[{time.strftime('%H:%M:%S')}] [Qt {level}] {message}"
    try:
        with _lock:
            with (LOG_DIR / "qt_warnings.log").open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
    except OSError:
        pass
    try:
        sys.__stderr__.write(line + "\n")
    except Exception:
        pass


_on_crash = None


def install(app=None, context_provider=None, on_crash=None) -> None:
    """装钩子。可重复调用（幂等），便于测试里换上下文。"""
    global _context_provider, _on_crash
    _context_provider = context_provider
    _on_crash = on_crash
    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook
    if app is not None:
        try:
            from PySide6.QtCore import qInstallMessageHandler

            qInstallMessageHandler(_qt_handler)
        except Exception:
            pass


# ---------------------------------------------------------------- 诊断包
def _tree(path: Path, depth: int = 2, max_items: int = 40) -> list[str]:
    """浅层目录树：不列文件清单，只给形状（版本目录 → 包目录）。"""
    lines: list[str] = []

    def walk(node: Path, prefix: str, level: int) -> None:
        if level > depth or len(lines) >= max_items:
            return
        try:
            children = sorted(node.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            return
        dirs = [c for c in children if c.is_dir()][:12]
        files = [c for c in children if c.is_file()]
        for child in dirs:
            count = 0
            try:
                count = sum(1 for _ in child.rglob("*") if _.is_file())
            except OSError:
                pass
            lines.append(f"{prefix}{child.name}\\  ({count} 文件)")
            walk(child, prefix + "    ", level + 1)
        if files and level <= 1:
            lines.append(f"{prefix}[{len(files)} 个文件]")

    walk(path, "", 1)
    return lines


def build_report(project: dict | None = None, extra: dict | None = None,
                 tree_root: str | Path | None = None) -> str:
    """一键诊断包正文。用户复制/另存这一段给 AI，就能定位大部分问题。"""
    parts: list[str] = [f"MatogeDerive 诊断包  {time.strftime('%Y-%m-%d %H:%M:%S')}", ""]
    parts.append("--- 环境 ---")
    for key, value in python_env().items():
        parts.append(f"  {key}: {value}")
    if project:
        parts += ["", "--- 当前项目 ---", json.dumps(project, ensure_ascii=False, indent=1, default=str)]
    if extra:
        parts += ["", "--- 运行状态 ---", json.dumps(extra, ensure_ascii=False, indent=1, default=str)]
    if tree_root:
        root = Path(tree_root)
        if root.is_dir():
            parts += ["", f"--- 目录结构：{root} ---"] + _tree(root)
    parts += ["", "--- 最近日志 ---", _recent_log_lines(120) or "（无）"]
    crash = sorted(LOG_DIR.glob(CRASH_GLOB), key=lambda p: p.stat().st_mtime, reverse=True)[:1]
    if crash:
        try:
            parts += ["", f"--- 最近崩溃：{crash[0].name} ---",
                      crash[0].read_text(encoding="utf-8", errors="replace")[:4000]]
        except OSError:
            pass
    return "\n".join(parts)


def report_path() -> Path:
    _ensure_dir()
    return LOG_DIR / f"diagnose_{time.strftime('%Y%m%d_%H%M%S')}.txt"


if __name__ == "__main__":  # 皮外调试：python diagnostics.py
    text = build_report(tree_root=HERE.parent.parent / "03_材质工作区" / "发布")
    out = report_path()
    out.write_text(text, encoding="utf-8")
    print(text[:1200])
    print(f"\n已写入 {out}")
