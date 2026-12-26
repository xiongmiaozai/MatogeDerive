# -*- coding: utf-8 -*-
"""把 zip 形式的资源包导入成项目目录。

资源包在网盘/论坛上基本都是 zip，直接解压就能当源包用。这里的口径：

- **优先用本机的 Bandizip 命令行**（`bz.exe`）：中文文件名、非标准压缩方法、
  zip 内嵌编码它都比 Python 的 zipfile 稳；找不到或失败再回退 zipfile。
- zip 里常见两种结构：根目录直接是包（有 `assets/minecraft`），或者外面套了
  一层同名目录。`detect_pack_root()` 两种都认，套几层都往下找一层。
- 解压必须防路径穿越：条目里带 `..` / 绝对路径一律拒绝，不许写到自己目录外面。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import zipfile
from pathlib import Path

# Bandizip 命令行的常见落点
_BANDIZIP_CANDIDATES = [
    r"C:\Program Files\Bandizip\bz.exe",
    r"C:\Program Files (x86)\Bandizip\bz.exe",
]

ARCHIVE_SUFFIXES = (".zip",)


def find_bandizip() -> Path | None:
    """本机 Bandizip 命令行（bz.exe）；没有就返回 None，走 zipfile 回退。"""
    for raw in _BANDIZIP_CANDIDATES:
        path = Path(raw)
        if path.is_file():
            return path
    found = shutil.which("bz")
    return Path(found) if found else None


def is_archive(path: Path | str) -> bool:
    p = Path(path)
    return p.is_file() and p.suffix.lower() in ARCHIVE_SUFFIXES


def archive_stem(zip_path: Path | str) -> str:
    """zip 名去掉扩展名，用来当项目/目录名。"""
    return Path(zip_path).stem


def _safe_members(zf: zipfile.ZipFile, dest: Path):
    """挑出安全的条目；带 .. 或绝对路径的直接拒绝。"""
    dest_resolved = dest.resolve()
    for info in zf.infolist():
        name = info.filename
        # 有些 zip 用反斜杠，统一一下
        normal = name.replace("\\", "/")
        if normal.startswith("/") or (len(normal) > 1 and normal[1] == ":"):
            raise ValueError(f"zip 里有绝对路径条目，拒绝解压：{name}")
        target = (dest / normal).resolve()
        if dest_resolved not in target.parents and target != dest_resolved:
            raise ValueError(f"zip 里有越界条目（../），拒绝解压：{name}")
        yield info, target


def _extract_zipfile(zip_path: Path, dest: Path) -> int:
    """Python 回退解压：带编码修补 + 路径穿越检查。返回解出的文件数。"""
    count = 0
    with zipfile.ZipFile(zip_path) as zf:
        for info, target in _safe_members(zf, dest):
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out, 1024 * 1024)
            count += 1
    return count


def extract(zip_path: Path | str, dest: Path | str, timeout: int = 1800) -> dict:
    """解压 zip 到 dest。返回 {ok, tool, files, error}。

    Bandizip 成功就不再走 Python；失败/不存在都回退 zipfile（兼容优先）。
    """
    zip_path = Path(zip_path)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    result = {"ok": False, "tool": "", "files": 0, "error": ""}

    bz = find_bandizip()
    if bz is not None:
        # bz x -o:<dir> -y -aoa <zip>：全部确认、覆盖同名，不弹任何窗
        cmd = [str(bz), "x", f"-o:{dest}", "-y", "-aoa", str(zip_path)]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0:
                result.update(ok=True, tool="Bandizip", files=_count_files(dest))
                return result
            result["error"] = f"Bandizip 退出码 {proc.returncode}"
        except Exception as exc:  # noqa: BLE001 — 失败就回退，不在这里终止
            result["error"] = f"Bandizip 调用失败：{exc}"

    try:
        files = _extract_zipfile(zip_path, dest)
        result.update(ok=True, tool="zipfile", files=files)
        result["error"] = ""
        return result
    except Exception as exc:  # noqa: BLE001
        result["error"] = (result["error"] + " / " if result["error"] else "") + f"zipfile 失败：{exc}"
        result["ok"] = False
        return result


def _count_files(root: Path) -> int:
    total = 0
    try:
        for _p in root.rglob("*"):
            if _p.is_file():
                total += 1
    except OSError:
        pass
    return total


def _looks_like_pack(path: Path) -> bool:
    return (path / "assets" / "minecraft").is_dir()


def detect_pack_root(root: Path | str, max_depth: int = 3) -> Path | None:
    """在解压出来的目录里找真正的资源包根（含 assets/minecraft 的那层）。

    zip 常常套一层同名目录；也有套两层（`包名/包名/assets`）的。
    根目录自己就是包时直接返回根目录。
    """
    root = Path(root)
    if not root.is_dir():
        return None
    if _looks_like_pack(root):
        return root
    current = [root]
    for _ in range(max_depth):
        nxt: list[Path] = []
        for parent in current:
            try:
                children = [p for p in parent.iterdir() if p.is_dir()]
            except OSError:
                continue
            for child in children:
                if child.name in ("__MACOSX",):
                    continue
                if _looks_like_pack(child):
                    return child
                nxt.append(child)
        current = nxt
        if not current:
            break
    return None


def _lift_single_dir(root: Path, pack_root: Path) -> Path:
    """zip 里套了一层同名目录时，把那层的内容提到 root，让包根正好等于 root。

    这样落盘结构就是 `<默认保存地址>\\源包\\<包名>\\{assets, pack.mcmeta}`，
    不会出现 `<包名>\\<包名>\\assets` 的多余一层。
    """
    try:
        children = list(root.iterdir())
    except OSError:
        return pack_root
    if len(children) != 1 or not children[0].is_dir() or children[0] != pack_root:
        return pack_root
    try:
        for item in list(pack_root.iterdir()):
            shutil.move(str(item), str(root / item.name))
        pack_root.rmdir()
    except OSError:
        return pack_root
    return root


def import_zip(zip_path: Path | str, project_dir: Path | str) -> dict:
    """一站式：解压到 `project_dir`，再找出包根（尽量让包根 = project_dir）。

    返回 {ok, pack_root, project_dir, tool, files, error}。
    解压成功但认不出包（没有 assets/minecraft）时 ok=False、error 说明原因，
    目录保留——用户可能想自己看一眼里面是什么。
    """
    zip_path = Path(zip_path)
    project_dir = Path(project_dir)
    info = extract(zip_path, project_dir)
    if not info["ok"]:
        return {**info, "pack_root": None, "project_dir": project_dir}
    pack_root = detect_pack_root(project_dir)
    if pack_root is None:
        return {
            **info,
            "ok": False,
            "pack_root": None,
            "project_dir": project_dir,
            "error": "解压完了，但里面没有 assets/minecraft，可能不是资源包（目录已保留）",
        }
    pack_root = _lift_single_dir(project_dir, pack_root)
    return {**info, "ok": True, "pack_root": pack_root, "project_dir": project_dir, "error": ""}


def default_project_dir(zip_path: Path | str, base: str | Path | None = None) -> Path:
    """默认导入位置：`<base>\\源包\\<zip 名>`；没给 base 就放在 zip 旁边的 `源包\\<zip 名>`。"""
    zip_path = Path(zip_path)
    stem = archive_stem(zip_path)
    root = Path(base) if base else zip_path.parent
    return root / "源包" / stem


if __name__ == "__main__":  # 手动核对：python pack_import.py <zip> [目标目录]
    import sys

    if len(sys.argv) < 2:
        print("用法：python pack_import.py <zip> [目标目录]")
        raise SystemExit(2)
    src = Path(sys.argv[1])
    target = Path(sys.argv[2]) if len(sys.argv) > 2 else default_project_dir(src)
    print("Bandizip:", find_bandizip())
    print("导入到:", target)
    print(import_zip(src, target))
