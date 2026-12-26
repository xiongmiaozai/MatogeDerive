# -*- coding: utf-8 -*-
"""Sync a derived lower-resolution resource pack from a source pack (any size).

The source pack is the source of truth; derived builds are test builds and must
never be edited directly. This tool used to assume the source was the 1024x
master pack. It now accepts any source pack and any smaller target resolution:

    --source      any resource pack folder
    --destination output folder (default: sibling of source, "Nx" replaced)
    --max-size    target long edge in pixels (must be smaller than source)

Changed/new source assets are copied or resized; unchanged assets are skipped by
source-hash so mtimes stay clean. The manifest is keyed by source folder and
source resolution, so switching sources never reuses another pack's hashes.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import math
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from PIL import Image, ImageFile
if __package__ in (None, ""):  # 直接以脚本方式跑（python core/xxx.py）时先把根补进 sys.path
    import sys as _sys0
    from pathlib import Path as _p0
    _sys0.path.insert(0, str(_p0(__file__).resolve().parent.parent))

from paths import ROOT  # noqa: E402  包化后统一用根锚点

ImageFile.LOAD_TRUNCATED_IMAGES = True

EXCLUDE_DIRS = {"_fix_backup", ".git", "__pycache__"}
EXCLUDE_FILES = {".DS_Store"}
RESERVED_FILES = {"pack.mcmeta"}
# Functional lookup/particle/environment textures must keep their source resolution.
# Grass/foliage colormaps and weather sprite sheets are not block textures to downscale.
PRESERVED_PREFIXES = (
    "assets/minecraft/colormap/",
    "assets/minecraft/textures/colormap/",
    "assets/minecraft/environment/",
    "assets/minecraft/textures/environment/",
    "assets/minecraft/textures/particle/",
)
MIN_TARGET = 16


class KeepMatcher:
    """决定哪些文件「原样拷贝、不缩放」。

    内置豁免（PRESERVED_PREFIXES）之外，还支持用户自定义规则。规则写法刻意
    做得可预测，不用正则：

    - `block/`、`assets/minecraft/textures/particle`  目录前缀（自动补尾部 `/`）
    - `*.png`、`block/*_top.png`                       通配（`*` `?` `[`）
    - `stone`、`block/glass`                           相对路径子串

    传进来的路径可以是绝对路径（Windows 反斜杠也认）：若落在源包内，会先转成
    相对路径再匹配，这样用户在界面里直接选一个目录/文件就能加规则。
    """

    def __init__(self, rules=None, source: Path | None = None, builtin: bool = True) -> None:
        self.prefixes: list[str] = list(PRESERVED_PREFIXES) if builtin else []
        self.globs: list[str] = []
        self.substrings: list[str] = []
        self.raw: list[str] = [str(r) for r in (rules or []) if str(r).strip()]
        source_str = str(source).replace("\\", "/").rstrip("/") if source else None
        for raw in self.raw:
            rule = raw.strip().replace("\\", "/")
            if not rule:
                continue
            if source_str and rule.lower().startswith(source_str.lower() + "/"):
                rule = rule[len(source_str) + 1 :]
            if rule.startswith("./"):
                rule = rule[2:]
            if any(ch in rule for ch in "*?["):
                self.globs.append(rule)
            elif rule.endswith("/"):
                self.prefixes.append(rule)
            elif "/" in rule and not Path(rule).suffix:
                # `block/stone_bricks` 这种既像目录又像无后缀路径：既按前缀也按子串。
                self.prefixes.append(rule + "/")
                self.substrings.append(rule)
            else:
                self.substrings.append(rule)

    def matches_builtin(self, rel_str: str) -> bool:
        return any(rel_str.startswith(prefix) for prefix in PRESERVED_PREFIXES)

    def matches(self, rel_str: str) -> bool:
        if self.matches_builtin(rel_str):
            return True
        padded = "/" + rel_str
        for prefix in self.prefixes:
            # 用户手输的 `block/` 也要能命中 `assets/minecraft/textures/block/x.png`，
            # 所以前缀既按"从头开始"比，也按"路径段开始"比。
            if rel_str.startswith(prefix) or ("/" + prefix) in padded:
                return True
        if self.globs:
            name = rel_str.rsplit("/", 1)[-1]
            for pattern in self.globs:
                if fnmatch.fnmatch(rel_str, pattern) or fnmatch.fnmatch(name, pattern):
                    return True
        return any(token in rel_str for token in self.substrings)

    def signature(self) -> list[str]:
        """写进清单的规则指纹：规则一改，受影响文件就会被重算。"""
        return sorted({r.strip().replace("\\", "/") for r in self.raw if r.strip()})



def sha256(path: Path, chunk: int = 4 * 1024 * 1024) -> str:
    """分块哈希：3 GB 母包一次性 read_bytes 会吃掉几 GB 内存峰值。"""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def target_size(width: int, height: int, max_size: int) -> tuple[int, int]:
    """普通贴图的缩放尺寸：按长边等比缩到 max_size。"""
    if max(width, height) <= max_size:
        return width, height
    scale = max_size / max(width, height)
    new_w = max(2, int(math.floor(width * scale / 2.0) * 2))
    new_h = max(2, int(math.floor(height * scale / 2.0) * 2))
    return min(new_w, max_size), min(new_h, max_size)


def animation_kind(width: int, height: int) -> tuple[str, float | None]:
    """判断竖条是否是 MC 动画，以及是否可疑。

    返回 ("strip", frames) 表示合法动画（帧高 == 贴图宽，帧数为整数）；
    ("suspect", ratio) 表示高大于宽、帧比接近整数但不整除，疑似动画但
    帧布局不合法——此时必须拒绝缩放，否则整条会被压扁成方块；
    ("none", None) 表示普通贴图。
    """
    if height <= width:
        return "none", None
    ratio = height / width
    frames = round(ratio)
    if frames >= 2 and abs(ratio - frames) < 1e-9:
        return "strip", float(frames)
    # 高大于宽、帧比不整除：MC 不会把它当动画，按长边缩放会把内容压扁。
    # 一律列为可疑并拒绝缩放，交人工判定。
    return "suspect", ratio


def is_animation_strip(width: int, height: int) -> bool:
    return animation_kind(width, height)[0] == "strip"


def plan_size(width: int, height: int, max_size: int) -> tuple[int, int]:
    """按 MC 的动图规矩算目标尺寸。

    Minecraft 认定动画贴图是竖条：**帧高 = 贴图宽度**，帧数 = 总高 / 宽。
    如果按长边等比缩放，竖条的长边永远是高度，宽度会被一并除以帧数：
    1024x8192（8 帧）会变成 32x256，MC 于是认为帧是 32x32，256 见方的
    火焰细节被压成 32 见方铺到方块面上——表现就是"动图被强行压成 1:1"。

    正确做法是**由宽度定缩放**，高度按帧数还原：
    new_w = min(w, max_size)，new_h = new_w * frames。
    这样 8 帧的岩浆在 256x 包里是 256x2048（每帧 256x256），而不是 32x256。
    """
    kind, frames = animation_kind(width, height)
    if kind == "strip" and frames:
        new_w = min(width, max_size)
        return new_w, int(new_w * frames)
    if kind == "suspect":
        # 帧比不整除：不缩放，原样保留，由调用方列入可疑清单人工判定。
        return width, height
    return target_size(width, height, max_size)


def iter_pack_files(pack: Path):
    for path in pack.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(pack)
        if any(part in EXCLUDE_DIRS for part in rel.parts[:-1]):
            continue
        if path.name in EXCLUDE_FILES:
            continue
        yield rel, path


def _png_size(path: Path) -> tuple[int, int] | None:
    try:
        with Image.open(path) as im:
            return im.size
    except Exception:  # noqa: BLE001 — 坏图不该影响分辨率推断
        return None


def detect_source_resolution(pack: Path, workers: int | None = None, keep_rules=None) -> int:
    """源包主分辨率：非豁免贴图里出现最多的那条边长。

    不能用全局最大边长：包里常有 1536/2048/3072 的单张画作或字体图（母包
    2746 张 1024 之外还有 2304/3072 的个别图），取最大会把主分辨率误判成
    3072，于是 2048 这种明显放大的目标也会被放行。取众数才等于"这个包是
    几倍分辨率"。

    统计时：豁免前缀（colormap/environment/particle）与用户自定义保留规则
    都不计；动画竖条只取帧宽（== 贴图宽），否则 64x384 的六帧岩浆会把边长
    算成 384。

    读 PNG 头是逐文件 IO，近 3000 张串行要 10 秒以上，这里并行读。
    """
    matcher = KeepMatcher(keep_rules, source=pack)
    targets: list[Path] = []
    for rel, path in iter_pack_files(pack):
        if path.suffix.lower() != ".png":
            continue
        rel_str = str(rel).replace("\\", "/")
        if matcher.matches(rel_str):
            continue
        targets.append(path)
    if not targets:
        return 0

    if workers is None or workers <= 0:
        workers = min(8, os.cpu_count() or 4)

    counts: dict[int, int] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for size in pool.map(_png_size, targets):
            if not size:
                continue
            width, height = size
            kind, _ = animation_kind(width, height)
            edge = min(width, height) if kind in {"strip", "suspect"} else max(width, height)
            counts[edge] = counts.get(edge, 0) + 1
    if not counts:
        return 0
    # 出现次数最多者优先；并列时取较大边长。
    return sorted(counts.items(), key=lambda kv: (kv[1], kv[0]), reverse=True)[0][0]


def resize_png(source: Path, destination: Path, max_size: int) -> tuple[tuple[int, int], tuple[int, int]]:
    """按通道独立缩放，绝不走 Pillow 的 RGBA 预乘路径。

    LabPBR 的 `_s` 贴图 alpha 是发光位，正常值就是 0。Pillow 对 RGBA 做
    resize 时会按 alpha 预乘再解回，alpha=0 的像素 RGB 会被整体乘成 0
    —— 光滑度/掩码/金属度在一次降采样里被清空，画面表现为这些方块
    "高光和效果消失"。数据贴图必须逐通道重采样。
    """
    with Image.open(source) as img:
        original = img.size
        new_size = plan_size(*original, max_size)
        work = img
        if work.mode not in {"RGBA", "RGB", "L", "LA"}:
            work = work.convert("RGBA")
        if new_size == original:
            resized = work.copy()
        elif work.mode in {"RGBA", "LA"}:
            is_spec = source.name.endswith("_s.png")
            band_count = len(work.split())
            bands = []
            for index, band in enumerate(work.split()):
                # `_s.G` 是金属 / F0 掩码（本包合法值为 0 / 230），不是连续标量。
                # LANCZOS 会在金属边缘生成中间值，把半金属纹理带进派生包。
                # `_s.A` 是 LabPBR 发光位（255=不发光），也必须点采样；插值会把
                # 离散发光区域糊成一大片（1024->128 时发光面积从 5.4% 涨到 23.5%）。
                discrete_spec_bands = {1, band_count - 1}
                if is_spec and index in discrete_spec_bands:
                    bands.append(band.resize(new_size, Image.Resampling.NEAREST))
                else:
                    bands.append(band.resize(new_size, Image.Resampling.LANCZOS))
            resized = Image.merge(work.mode, bands)
        else:
            resized = work.resize(new_size, Image.Resampling.LANCZOS)
        destination.parent.mkdir(parents=True, exist_ok=True)
        resized.save(destination, format="PNG", optimize=False)
        return original, new_size


def update_destination_mcmeta(
    destination: Path,
    brand: str,
    max_size: int,
    version: str,
    version_range: str,
    pack_format: int,
    min_format: int,
    max_format: int,
    extra_desc: str = "",
) -> None:
    mcmeta = destination / "pack.mcmeta"
    data = json.loads(mcmeta.read_text(encoding="utf-8")) if mcmeta.exists() else {"pack": {}}
    pack = data.setdefault("pack", {})
    desc = f"§b{brand} {max_size}x内测版本{version} \n§a[{version_range}]"
    # 迁移镜像的标注行：由调用方给出（源包 .matoge.json 里的 target_version），
    # 不能在这里硬写，否则会把"镜像/母版"的区分抹掉。
    if extra_desc:
        desc += "\n" + extra_desc
    pack["description"] = desc
    # Legacy versions (<= format 64) use pack_format + supported_formats.
    # New versions (> format 64) require min_format/max_format. The range must
    # be split: one legacy range and one new range, not a mixed 15..97 range.
    pack["pack_format"] = pack_format
    pack["supported_formats"] = {
        "min_inclusive": pack_format,
        "max_inclusive": max_format if max_format <= 64 else 64,
    }
    pack["min_format"] = min_format
    pack["max_format"] = max_format
    mcmeta.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_manifest(path: Path, source: Path, source_resolution: int) -> dict[str, dict]:
    """读取清单，并把旧的扁平格式迁移成带源信息的结构。

    旧清单是 `{相对路径: {sha256, bytes}}`，没有记录它是从哪个源生成的。
    迁移时直接把当前源写进 meta：即便源换了，逐文件哈希比对也会让所有
    文件判定为"变了"并重建，不会漏写——迁移只会多花一次全量，不会错写。
    """
    if not path.exists():
        return {"meta": {"source": str(source), "source_resolution": source_resolution}, "files": {}}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"meta": {"source": str(source), "source_resolution": source_resolution}, "files": {}}
    if "files" in raw and isinstance(raw["files"], dict):
        raw.setdefault("meta", {})
        raw["meta"]["source"] = str(source)
        raw["meta"]["source_resolution"] = source_resolution
        return raw
    return {
        "meta": {"source": str(source), "source_resolution": source_resolution, "migrated_from": "flat"},
        "files": raw if isinstance(raw, dict) else {},
    }


def default_destination(source: Path, max_size: int) -> Path:
    """默认输出目录：同级目录，把源名字里的 `Nx` 换成目标 `Mx`。"""
    name = source.name
    for tag in ("2048x", "1024x", "512x", "256x", "128x", "64x", "32x", "16x"):
        if tag in name:
            return source.parent / name.replace(tag, f"{max_size}x")
    return source.parent / f"{name} {max_size}x"


def _process_one(
    rel: Path,
    source_path: Path,
    destination_path: Path,
    is_preserved: bool,
    previous,
    force: bool,
    max_size: int,
    fast: bool,
    builtin_preserved: bool = False,
) -> dict:
    """处理单个文件：快路径跳过哈希，其余按原规则复制/逐通道缩放。

    返回值是纯数据（不碰共享状态），所以可以丢进线程池并发跑。
    PNG 缩放和 SHA256 都在 C 层释放 GIL，多线程是真并行，不是排队。

    `is_preserved` 为真时原样拷贝、不改分辨率（内置豁免或用户自定义保留规则）。
    旧清单没有 `keep` 字段，此时退回按内置豁免判断，避免用户只加了一条规则
    就把整包全量重算。
    """
    stat = source_path.stat()
    previous_sha = previous.get("sha256") if isinstance(previous, dict) else None
    destination_exists = destination_path.exists()
    previous_keep = previous.get("keep") if isinstance(previous, dict) else None
    if previous_keep is None:
        previous_keep = builtin_preserved
    keep_changed = bool(previous_sha) and bool(previous_keep) != bool(is_preserved)

    # 快路径：源文件大小 + mtime_ns 与清单记录一致、目标文件还在、保留身份没变，
    # 就没有理由再把 3 GB 母包读一遍算哈希。mtime 变了才回退到内容哈希，宁可多
    # 缩一次也不会漏缩（内容变了但 mtime 被刻意保住属于极端情况，用 --force 兜底）。
    if (
        fast
        and not force
        and not keep_changed
        and previous_sha
        and previous.get("bytes") == stat.st_size
        and previous.get("mtime_ns") == stat.st_mtime_ns
        and destination_exists
    ):
        return {
            "rel": str(rel),
            "sha": previous_sha,
            "bytes": stat.st_size,
            "mtime_ns": stat.st_mtime_ns,
            "keep": bool(is_preserved),
            "kind": "unchanged",
            "changed": False,
            "hashed": False,
            "sizes": None,
            "suspect": False,
            "oversized": False,
        }

    source_hash = sha256(source_path)
    unchanged_hash = (
        not force
        and not keep_changed
        and previous_sha == source_hash
        and destination_exists
    )
    changed = force or keep_changed or not unchanged_hash
    record = {
        "rel": str(rel),
        "sha": source_hash,
        "bytes": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "keep": bool(is_preserved),
        "kind": "unchanged",
        "changed": changed,
        "hashed": True,
        "sizes": None,
        "suspect": False,
        "oversized": False,
    }

    if rel.name in RESERVED_FILES:
        record["kind"] = "reserved"
        return record

    if source_path.suffix.lower() != ".png":
        if changed:
            destination_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_path, destination_path)
            record["kind"] = "copied_non_png"
        return record

    if is_preserved:
        if changed:
            destination_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_path, destination_path)
            record["kind"] = "preserved"
        return record

    if not changed:
        return record

    original, new_size = resize_png(source_path, destination_path, max_size)
    kind, _ = animation_kind(*original)
    record["sizes"] = (original, new_size)
    if kind == "suspect":
        record["suspect"] = True
        record["kind"] = "suspect"
    elif new_size == original:
        record["kind"] = "skipped_small"
    else:
        record["kind"] = "resized"
    # 动画竖条按帧宽定尺寸，总高必然超过 max_size，不算超限；
    # 可疑竖条是刻意保持原尺寸，同样不算超限（已单独列入 suspects）。
    if max(new_size) > max_size and not is_animation_strip(*new_size) and kind != "suspect":
        record["oversized"] = True
    return record


def sync(
    source: Path,
    destination: Path | None,
    max_size: int,
    manifest_path: Path | None,
    brand: str,
    version: str,
    version_range: str,
    pack_format: int,
    min_format: int,
    max_format: int,
    prune: bool,
    force: bool,
    progress=None,
    log=None,
    detail: bool = False,
    workers: int | None = None,
    fast: bool = True,
    keep_rules=None,
    should_stop=None,
    extra_desc: str = "",
) -> dict:
    """执行派生同步，返回统计字典（供 CLI 与 GUI 共用）。

    log(message, level) 是本轮新增的日志回调：GUI 用它填日志页，CLI 用它
    打阶段信息。level 取 info / ok / warn / error。

    keep_rules 是用户自定义的「只拷贝、不缩放」规则（目录前缀 / 通配 / 子串），
    与内置豁免合并生效。规则里可以写绝对路径：落在源包内的会被转成相对路径。

    should_stop 是可选的无参回调，返回 True 表示用户点了中止：已经提交的任务
    会跑完（cancel 只能拦未开始的），随后跳过校验、mcmeta 与清单写入，
    统计里带 cancelled=True 与已处理数量。不写清单是为了让下次重跑把没做完的
    文件重新补上，而不是被记成「已完成」。
    """
    started = time.time()

    def emit(message: str, level: str = "info") -> None:
        if log:
            log(message, level)

    source = source.resolve()
    if not source.is_dir():
        raise SystemExit(f"Source pack not found: {source}")
    if max_size < MIN_TARGET:
        raise SystemExit(f"Target {max_size}px is below the {MIN_TARGET}px minimum.")

    matcher = KeepMatcher(keep_rules, source=source)
    keep_signature = matcher.signature()

    emit(f"源包：{source}")
    if keep_signature:
        emit(f"保留规则（原样拷贝、不缩放）：{len(keep_signature)} 条 → " + "、".join(keep_signature[:8]))
    source_resolution = detect_source_resolution(source, keep_rules=keep_rules)
    if source_resolution and max_size >= source_resolution:
        raise SystemExit(
            f"Target {max_size}px is not smaller than source resolution {source_resolution}px. "
            "No upscale is performed; pick a smaller target."
        )
    emit(f"源分辨率：{source_resolution}px → 目标 {max_size}px（缩放比 {max_size / source_resolution:.4f}）" if source_resolution else f"目标：{max_size}px")

    if destination is None:
        destination = default_destination(source, max_size)
    destination = destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    emit(f"输出目录：{destination}")

    if manifest_path is None:
        manifest_dir = ROOT / "manifests"
        manifest_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = manifest_dir / f"matoge_hibiki_{max_size}_manifest.json"
    manifest_path = manifest_path.resolve()
    manifest = load_manifest(manifest_path, source, source_resolution)
    previous_files = manifest.get("files", {})
    emit(f"清单：{manifest_path}（已记录 {len(previous_files)} 个文件）")

    source_files = {rel: path for rel, path in iter_pack_files(source)}
    total = len(source_files)
    emit(f"扫描完成：源包 {total} 个文件")

    if workers is None or workers <= 0:
        workers = min(8, os.cpu_count() or 4)
    emit(f"并发线程：{workers}{'' if fast else '（快路径已关闭，全部重新哈希）'}")

    copied = resized = preserved_count = unchanged = new_files = skipped_small = 0
    oversized: list[str] = []
    suspects: list[str] = []
    failures: list[str] = []
    changes: list[dict] = []
    next_files: dict[str, dict] = {}

    tasks = []
    for rel, source_path in sorted(source_files.items()):
        rel_str = str(rel).replace("\\", "/")
        tasks.append(
            (
                rel,
                source_path,
                destination / rel,
                matcher.matches(rel_str),
                previous_files.get(str(rel)),
            )
        )

    last_log = started
    progress_started = time.time()
    cancelled = False
    processed = 0
    consumed: set = set()   # 已经从 future 取过结果的，收尾时不重复统计
    with ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {
            pool.submit(
                _process_one,
                *task,
                force,
                max_size,
                fast,
                builtin_preserved=matcher.matches_builtin(str(task[0]).replace("\\", "/")),
            ): task[0]
            for task in tasks
        }
        for index, future in enumerate(as_completed(future_map), start=1):
            # 每 16 个查一次中止，别为每个文件加一次回调开销
            if should_stop is not None and index % 16 == 0 and should_stop():
                cancelled = True
                for pending in future_map:
                    pending.cancel()
                emit(f"用户中止：已完成 {processed}/{total}，正在收尾已提交的任务…", "warn")
                # 已开始的在途任务会跑完，把它们的结果吃掉，统计才和磁盘上的文件对得上
                for pending, rel_pending in future_map.items():
                    if pending in consumed or pending.cancelled():
                        continue
                    try:
                        record = pending.result()
                    except Exception:  # noqa: BLE001
                        continue
                    processed += 1
                    kind = record["kind"]
                    if kind == "resized":
                        resized += 1
                    elif kind == "preserved":
                        preserved_count += 1
                    elif kind == "copied_non_png":
                        copied += 1
                    elif kind == "skipped_small":
                        skipped_small += 1
                    elif kind == "suspect":
                        suspects.append(record["rel"])
                        skipped_small += 1
                    elif kind == "unchanged":
                        unchanged += 1
                break
            rel = future_map[future]
            try:
                record = future.result()
            except Exception as exc:  # noqa: BLE001 — 单文件失败不该毁掉整轮
                rel_str = str(rel).replace("\\", "/")
                failures.append(f"{rel_str}: {type(exc).__name__}: {exc}")
                emit(f"失败 {rel_str}：{type(exc).__name__}: {exc}", "error")
                continue

            processed += 1
            consumed.add(future)
            kind = record["kind"]
            if kind == "resized":
                resized += 1
            elif kind == "preserved":
                preserved_count += 1
            elif kind == "copied_non_png":
                copied += 1
            elif kind == "skipped_small":
                skipped_small += 1
            elif kind == "suspect":
                suspects.append(record["rel"])
                skipped_small += 1
            elif kind == "unchanged":
                unchanged += 1
            # reserved（pack.mcmeta）不计入任何计数：它由本工具重新生成。

            if record["changed"]:
                new_files += 1
                if record["sizes"]:
                    (ow, oh), (nw, nh) = record["sizes"]
                    changes.append(
                        {"rel": record["rel"], "from": f"{ow}x{oh}", "to": f"{nw}x{nh}", "kind": kind}
                    )
                else:
                    changes.append({"rel": record["rel"], "from": "-", "to": "-", "kind": kind})
                if detail and kind != "preserved":
                    entry = changes[-1]
                    emit(f"变更 {entry['kind']}：{entry['rel']}  {entry['from']} → {entry['to']}", "ok")
            if record["oversized"]:
                oversized.append(record["rel"])
                emit(f"超限：{record['rel']} 长边超过 {max_size}px", "warn")

            next_files[record["rel"]] = {
                "sha256": record["sha"],
                "bytes": record["bytes"],
                "mtime_ns": record["mtime_ns"],
                "keep": bool(record.get("keep")),
            }

            if progress and (index % 25 == 0 or index == total):
                progress(index, total, record["rel"], new_files)
            now = time.time()
            if log and index >= 25 and (now - last_log >= 2.0 or index == total):
                last_log = now
                elapsed = now - progress_started
                rate = index / elapsed if elapsed else 0
                eta = (total - index) / rate if rate else 0
                emit(
                    f"进度 {index}/{total}（{index / total * 100:.1f}%）· 新/改 {new_files} · "
                    f"转换已用 {elapsed:.1f}s · 剩约 {eta:.1f}s · {rate:.0f} 文件/s"
                )

    if cancelled:
        elapsed = time.time() - started
        custom_kept = sum(
            1
            for rel, meta in next_files.items()
            if meta.get("keep") and not matcher.matches_builtin(rel.replace("\\", "/"))
        )
        emit(
            f"已中止：处理 {processed}/{total} 个文件 · 耗时 {elapsed:.1f}s · "
            "未写入清单，下次重跑会补做剩余文件",
            "warn",
        )
        return {
            "source": str(source),
            "destination": str(destination),
            "source_resolution": source_resolution,
            "target": max_size,
            "scale_ratio": round(max_size / source_resolution, 4) if source_resolution else None,
            "new_changed": new_files,
            "resized_png": resized,
            "preserved_png": preserved_count,
            "preserved_custom": custom_kept,
            "keep_rules": keep_signature,
            "copied_non_png": copied,
            "unchanged": unchanged,
            "skipped_already_small": skipped_small,
            "suspect_animation": suspects,
            "oversized": oversized,
            "missing_after_sync": [],
            "absent_in_source": [],
            "pruned": 0,
            "manifest": str(manifest_path),
            "files_total": total,
            "workers": workers,
            "fast": fast,
            "elapsed_seconds": round(elapsed, 2),
            "failures": failures,
            "changes": changes[:500],
            "cancelled": True,
            "processed": processed,
        }

    emit("校验输出目录中缺失/多余的文件…")
    destination_files = {rel: path for rel, path in iter_pack_files(destination)}
    source_tracked = {rel for rel in source_files if rel.name not in RESERVED_FILES}
    destination_tracked = {rel for rel in destination_files if rel.name not in RESERVED_FILES}
    missing_in_destination = sorted(source_tracked - destination_tracked)
    absent_in_source = sorted(destination_tracked - source_tracked)
    if missing_in_destination:
        emit(f"警告：{len(missing_in_destination)} 个源文件未出现在输出目录", "warn")
    if absent_in_source:
        emit(f"输出目录有 {len(absent_in_source)} 个文件在源中已不存在（{'已删除' if prune else '保留'}）", "warn")

    pruned = 0
    if prune:
        for rel in absent_in_source:
            destination_files[rel].unlink()
            pruned += 1
        if pruned:
            emit(f"已删除 {pruned} 个源中已不存在的文件", "warn")

    update_destination_mcmeta(
        destination,
        brand,
        max_size,
        version,
        version_range,
        pack_format,
        min_format,
        max_format,
        extra_desc,
    )
    emit(f"pack.mcmeta：{brand} {max_size}x {version} · 格式 {pack_format} / {min_format}-{max_format}"
         + (f" · {extra_desc}" if extra_desc else ""))

    next_manifest = {
        "meta": {
            "source": str(source),
            "source_resolution": source_resolution,
            "target": max_size,
            "brand": brand,
            "version": version,
            "keep_rules": keep_signature,
            "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        },
        "files": next_files,
    }
    manifest_path.write_text(json.dumps(next_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    elapsed = time.time() - started
    # 清单键在 Windows 上是反斜杠，比对内置前缀要先归一化，否则内置豁免会被
    # 误算进"自定义规则"里（数字虚高，用户会以为自己的规则命中了整包）。
    custom_kept = sum(
        1
        for rel, meta in next_files.items()
        if meta.get("keep") and not matcher.matches_builtin(rel.replace("\\", "/"))
    )
    emit(
        f"完成：新/改 {new_files} · 未变化 {unchanged} · 重采样 {resized} · "
        f"原样保留 {preserved_count}（其中按自定义规则 {custom_kept}）· 非 PNG {copied} · "
        f"耗时 {elapsed:.1f}s · {total / elapsed:.0f} 文件/s",
        "ok",
    )
    if failures:
        emit(f"{len(failures)} 个文件处理失败，已在统计中列出", "error")

    return {
        "source": str(source),
        "destination": str(destination),
        "source_resolution": source_resolution,
        "target": max_size,
        "scale_ratio": round(max_size / source_resolution, 4) if source_resolution else None,
        "new_changed": new_files,
        "resized_png": resized,
        "preserved_png": preserved_count,
        "preserved_custom": custom_kept,
        "keep_rules": keep_signature,
        "copied_non_png": copied,
        "unchanged": unchanged,
        "skipped_already_small": skipped_small,
        "suspect_animation": suspects,
        "oversized": oversized,
        "missing_after_sync": [str(p) for p in missing_in_destination],
        "absent_in_source": [str(p) for p in absent_in_source],
        "pruned": pruned,
        "manifest": str(manifest_path),
        "files_total": total,
        "workers": workers,
        "fast": fast,
        "elapsed_seconds": round(elapsed, 2),
        "failures": failures,
        "changes": changes[:500],
        "cancelled": False,
        "processed": total,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Sync a derived resource pack (smaller target) from any source pack."
    )
    # 源不再写死 1024 母包：任意资源包目录都可作为源，但目标必须更小。
    parser.add_argument("--source", type=Path, default=Path(r"D:\mc\光影开发\03_材质工作区\发布\1.20.1\Matoge_Hibiki 1024x Pre-alpha（Dev）1.2"))
    parser.add_argument("--destination", type=Path, default=None, help="输出目录；默认与源同级并把 Nx 换成目标 Mx")
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--max-size", type=int, default=512, help="目标长边像素，必须小于源分辨率")
    parser.add_argument("--brand", default="Matoge_Hibiki")
    parser.add_argument("--version", default="1.0")
    parser.add_argument("--version-range", default="1.14-26.3")
    parser.add_argument("--pack-format", type=int, default=15, help="Legacy pack_format used by formats <=64")
    parser.add_argument("--min-format", type=int, default=65, help="New-format minimum; formats >64")
    parser.add_argument("--max-format", type=int, default=97)
    parser.add_argument("--prune", action="store_true", help="Delete destination files absent from source (off by default).")
    parser.add_argument("--force", action="store_true", help="Regenerate destination assets even when the manifest source hash matches.")
    parser.add_argument("--report", type=Path, default=None, help="把本轮统计写成 JSON 报告")
    parser.add_argument("--workers", type=int, default=None, help="并发线程数（默认 min(8, CPU 数)）")
    parser.add_argument("--no-fast", action="store_true", help="关闭 mtime 快路径，全部重新哈希")
    parser.add_argument("--verbose", action="store_true", help="逐个打印变更文件")
    parser.add_argument("--log-file", type=Path, default=None, help="把日志同时写进文件")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument(
        "--keep",
        action="append",
        default=None,
        metavar="RULE",
        help="只拷贝、不缩放的规则，可重复。/dir/ 为目录前缀，含 * 为通配，其余为相对路径子串",
    )
    args = parser.parse_args()

    def progress(index: int, total: int, rel: str, new_files: int) -> None:
        if not args.quiet:
            print(f"\r[{index}/{total}] {rel}  新/改 {new_files}", end="", flush=True)

    log_handle = None
    if args.log_file:
        args.log_file.parent.mkdir(parents=True, exist_ok=True)
        log_handle = args.log_file.open("a", encoding="utf-8")

    def log(message: str, level: str = "info") -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {message}"
        if not args.quiet:
            if not args.verbose and level == "ok" and message.startswith("变更 "):
                pass
            else:
                print(("\r" if message.startswith("进度") else "") + line)
        if log_handle:
            log_handle.write(line + "\n")
            log_handle.flush()

    stats = sync(
        source=args.source,
        destination=args.destination,
        max_size=args.max_size,
        manifest_path=args.manifest,
        brand=args.brand,
        version=args.version,
        version_range=args.version_range,
        pack_format=args.pack_format,
        min_format=args.min_format,
        max_format=args.max_format,
        prune=args.prune,
        force=args.force,
        progress=progress,
        log=log,
        detail=args.verbose,
        workers=args.workers,
        fast=not args.no_fast,
        keep_rules=args.keep,
    )
    if log_handle:
        log_handle.close()
    if not args.quiet:
        print()
        print(f"Source:      {stats['source']}  ({stats['source_resolution']}px)")
        print(f"Destination: {stats['destination']}  ({stats['target']}px, ratio {stats['scale_ratio']})")
        print(f"New/changed: {stats['new_changed']}")
        print(f"Resized PNG: {stats['resized_png']}")
        print(f"Preserved functional PNG: {stats['preserved_png']} (custom rules: {stats.get('preserved_custom', 0)})")
        print(f"Copied non-PNG: {stats['copied_non_png']}")
        print(f"Unchanged:   {stats['unchanged']}")
        print(f"Already <= target (not scaled): {stats['skipped_already_small']}")
        print(f"Missing after sync: {len(stats['missing_after_sync'])}")
        print(f"Absent in source: {len(stats['absent_in_source'])}{' (pruned)' if args.prune else ' (not deleted)'}")
        print(f"Workers:     {stats['workers']} (fast path {'on' if stats['fast'] else 'off'})")
        print(f"Elapsed:     {stats['elapsed_seconds']}s")
        print(f"Manifest:    {stats['manifest']}")
    if stats["suspect_animation"]:
        print(f"Suspect animation strips (left unscaled): {len(stats['suspect_animation'])}")
        for item in stats["suspect_animation"][:10]:
            print(f"  {item}")
    if stats["failures"]:
        print(f"Failed files: {len(stats['failures'])}")
        for item in stats["failures"][:10]:
            print(f"  {item}")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(stats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if stats["failures"]:
        raise SystemExit(f"{len(stats['failures'])} file(s) failed; see report.")
    if stats["oversized"]:
        raise SystemExit(f"Oversized textures remain: {stats['oversized'][:10]}")
    if not args.quiet:
        print("Texture max size: OK")


if __name__ == "__main__":
    main()
