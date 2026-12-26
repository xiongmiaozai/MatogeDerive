# -*- coding: utf-8 -*-
"""不缩放（原样拷贝）规则的回归：新增规则要生效、撤销规则也要生效。

跑法：python tests/test_keep_rules.py
全部用临时目录合成贴图，不碰真实母包。
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import core.sync_pack_resolution as spr  # noqa: E402

TEX = "assets/minecraft/textures"


def make_png(path: Path, size: tuple[int, int], color=(120, 90, 60, 255)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", size, color).save(path)


def build_pack(root: Path) -> None:
    block = root / TEX / "block"
    for name in ("stone", "glass", "brick"):
        make_png(block / f"{name}.png", (64, 64))
    make_png(block / "keep_me.png", (64, 64), (200, 40, 40, 255))
    make_png(block / "fancy_top.png", (64, 64), (40, 200, 40, 255))
    make_png(root / TEX / "block" / "sub" / "nested.png", (64, 64), (40, 40, 200, 255))
    (root / "pack.mcmeta").write_text('{"pack": {"description": "t", "pack_format": 15}}', encoding="utf-8")


def run(source: Path, dest: Path, manifest: Path, keep=None) -> dict:
    return spr.sync(
        source=source,
        destination=dest,
        max_size=16,
        manifest_path=manifest,
        brand="Test",
        version="0.1",
        version_range="1.20",
        pack_format=15,
        min_format=65,
        max_format=97,
        prune=False,
        force=False,
        keep_rules=keep,
    )


def size_of(path: Path) -> tuple[int, int]:
    with Image.open(path) as im:
        return im.size


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / "src 64x"
        dest = root / "out 16x"
        manifest = root / "manifest.json"
        build_pack(source)
        block = dest / TEX / "block"

        # 1 没有任何规则：全部缩到 16x16
        run(source, dest, manifest)
        assert size_of(block / "keep_me.png") == (16, 16), size_of(block / "keep_me.png")
        print("1 默认全部缩放            OK")

        # 2 精确文件规则：该张原样 64x64，其他仍是 16x16
        run(source, dest, manifest, keep=["assets/minecraft/textures/block/keep_me.png"])
        assert size_of(block / "keep_me.png") == (64, 64), size_of(block / "keep_me.png")
        assert size_of(block / "stone.png") == (16, 16)
        print("2 精确文件不缩放          OK")

        # 3 撤销规则：要保持原尺寸的那张回落成 16x16（keep 变化触发重算）
        stats = run(source, dest, manifest)
        assert size_of(block / "keep_me.png") == (16, 16), size_of(block / "keep_me.png")
        assert stats["preserved_custom"] == 0
        print("3 撤销规则重新缩放        OK")

        # 4 通配规则
        run(source, dest, manifest, keep=["*_top.png"])
        assert size_of(block / "fancy_top.png") == (64, 64)
        assert size_of(block / "stone.png") == (16, 16)
        print("4 通配 * 规则             OK")

        # 5 目录前缀
        run(source, dest, manifest, keep=["assets/minecraft/textures/block/sub/"])
        assert size_of(block / "sub" / "nested.png") == (64, 64)
        assert size_of(block / "fancy_top.png") == (16, 16)
        print("5 目录前缀规则            OK")

        # 6 子串规则 + 绝对路径自动转相对
        abs_path = str(source / TEX / "block" / "keep_me.png")
        stats = run(source, dest, manifest, keep=[abs_path, "brick"])
        assert size_of(block / "keep_me.png") == (64, 64)
        assert size_of(block / "brick.png") == (64, 64)
        assert stats["preserved_custom"] == 2
        print("6 子串 / 绝对路径规则     OK")

        # 7 规则写进清单，且在规则不变时命中快路径（第二轮 unchanged）
        data = json.loads(manifest.read_text(encoding="utf-8"))
        assert data["meta"]["keep_rules"], data["meta"]
        again = run(source, dest, manifest, keep=[abs_path, "brick"])
        assert again["unchanged"] == again["files_total"], (again["unchanged"], again["files_total"])
        print("7 规则入清单 + 快路径     OK")

        # 8 保留的贴图不计入源分辨率众数统计
        matcher = spr.KeepMatcher(["block/sub/"])
        assert matcher.matches(f"{TEX}/block/sub/nested.png")
        assert not matcher.matches(f"{TEX}/block/stone.png")
        print("8 匹配器语义              OK")

    print("ALL PASS")


if __name__ == "__main__":
    main()
