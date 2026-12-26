# -*- coding: utf-8 -*-
"""把派生好的目录打包成 zip 资源包（能直接丢进 `resourcepacks`）。

口径：

- **zip 根就是包根**：`assets/`、`pack.mcmeta`、`pack.png` 在压缩包最顶层，
  不带外层目录名。多套一层的话游戏认不出来，需要自己再解压一次。
- 中文文件名照原样写 UTF-8（Python 会自动打上 0x800 标志位），
  资源包里的中文贴图名、说明文件都能正常显示。
- 压缩级别默认 1（最快）：包体里绝大部分是已经压过的 PNG，deflate 再使劲压
  收益很小，时间却翻倍。
- 不跟着软链接往外跑，也不会把 `.DS_Store`、`Thumbs.db`、`__MACOSX` 打进去。
"""
from __future__ import annotations

import os
import time
import zipfile
from pathlib import Path

# 打包时一律跳过的东西：系统垃圾 / 编辑器缓存 / 我们自己的清单
SKIP_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini", "__MACOSX", ".git"}
SKIP_SUFFIXES = (".bak", ".tmp", ".swp")
MANIFEST_NAME = ".matoge_derive_manifest.json"

DEFAULT_LEVEL = 1


def looks_like_pack(path: Path | str) -> bool:
    p = Path(path)
    return p.is_dir() and (p / "assets" / "minecraft").is_dir()


def default_zip_path(pack_dir: Path | str) -> Path:
    """默认落在包目录旁边，名字就是目录名：`<父目录>\\<包名>.zip`。"""
    pack_dir = Path(pack_dir)
    return pack_dir.parent / f"{pack_dir.name}.zip"


def _skip(rel_parts: tuple[str, ...], name: str) -> bool:
    if name in SKIP_NAMES:
        return True
    if name == MANIFEST_NAME:
        # 清单是软件自己的东西，进游戏不需要
        return True
    if name.lower().endswith(SKIP_SUFFIXES):
        return True
    return False


def iter_files(pack_dir: Path):
    """按稳定顺序列出 (绝对路径, zip 内相对路径)。"""
    root = Path(pack_dir)
    for current, dirs, files in os.walk(root):
        cur = Path(current)
        dirs[:] = sorted(d for d in dirs if d not in SKIP_NAMES)
        rel_dir = cur.relative_to(root)
        for name in sorted(files):
            if _skip(tuple(rel_dir.parts), name):
                continue
            full = cur / name
            if not full.is_file():
                continue
            rel = full.relative_to(root)
            yield full, rel.as_posix()


def count_files(pack_dir: Path | str) -> int:
    return sum(1 for _ in iter_files(pack_dir))


def export_zip(
    pack_dir: Path | str,
    zip_path: Path | str | None = None,
    level: int = DEFAULT_LEVEL,
    should_stop=None,
    on_progress=None,
) -> dict:
    """把 pack_dir 打成 zip。返回 {ok, path, files, bytes, seconds, error, cancelled}。

    should_stop：每 64 个文件查一次，返回 True 就停手并删掉半成品。
    on_progress(index, total, rel)：给界面刷进度用。
    """
    pack_dir = Path(pack_dir)
    zip_path = Path(zip_path) if zip_path else default_zip_path(pack_dir)
    result = {
        "ok": False,
        "path": zip_path,
        "files": 0,
        "bytes": 0,
        "seconds": 0.0,
        "error": "",
        "cancelled": False,
    }
    if not pack_dir.is_dir():
        result["error"] = f"目录不存在：{pack_dir}"
        return result

    entries = list(iter_files(pack_dir))
    total = len(entries)
    if not total:
        result["error"] = "目录是空的，没什么可打包"
        return result

    zip_path.parent.mkdir(parents=True, exist_ok=True)
    # 先写临时文件，成了再改名：中途崩/取消都不会留下一个看着正常实则半截的 zip
    tmp_path = zip_path.with_name(zip_path.name + ".part")
    started = time.time()
    done = 0
    try:
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED, compresslevel=max(1, min(9, level))) as zf:
            for full, rel in entries:
                if should_stop is not None and done % 64 == 0 and should_stop():
                    result["cancelled"] = True
                    result["error"] = "已取消"
                    break
                zf.write(full, arcname=rel)
                done += 1
                if on_progress is not None:
                    on_progress(done, total, rel)
        if result["cancelled"]:
            tmp_path.unlink(missing_ok=True)
            return result
        os.replace(tmp_path, zip_path)
    except Exception as exc:  # noqa: BLE001 — 打包失败要如实报给界面，不能假装成功
        tmp_path.unlink(missing_ok=True)
        result["error"] = f"{type(exc).__name__}: {exc}"
        return result

    result.update(
        ok=True,
        files=done,
        bytes=zip_path.stat().st_size,
        seconds=round(time.time() - started, 2),
        error="",
    )
    return result


if __name__ == "__main__":  # 手动核对：python pack_export.py <包目录> [输出 zip]
    import sys

    if len(sys.argv) < 2:
        print("用法：python pack_export.py <包目录> [输出 zip]")
        raise SystemExit(2)
    src = Path(sys.argv[1])
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    print(export_zip(src, dst))
