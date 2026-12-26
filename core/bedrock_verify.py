# -*- coding: utf-8 -*-
"""基岩转换产物的自检（不依赖开游戏）。

只回答两件事：**这个包结构上能不能被基岩加载**、**通道数值像不像话**。

- fail：结构性问题，装上去一定出问题（缺 manifest / 缺 capabilities:["pbr"]、
  texture_set 声明的文件不存在、MERS 与基色尺寸不一致）。
- warn：数值落在不常见的区间，写进报告留痕，不阻断——基岩转换的金属/粗糙
  口径本来就是作者拍板的，工具只负责把可疑的地方指出来。

阈值口径（参考带，不是验收闸）：
  金属占比 > 90%      → 可能金属判定过松（整张图都被当成金属）
  粗糙均值 < 3        → 几乎全光滑，通常意味着 _s.R 缺失或反相
  法线 Z 均值 < 180   → 法线可能反向/坏损（正常在 220~255）
  SSS 与金属同时高    → 两者互斥，同一张图不该都大
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
from PIL import Image

import core.bedrock_convert as bc
# texture_set 里三个槽位 → 可能出现的文件后缀
SLOT_KEYS = (
    ("color", ("png", "tga", "jpg")),
    ("metalness_emissive_roughness_subsurface", ("tga", "png")),
    ("normal", ("tga", "png")),
)


def _resolve(folder: Path, stem: str, exts: tuple[str, ...]) -> Path | None:
    for ext in exts:
        p = folder / f"{stem}.{ext}"
        if p.is_file():
            return p
    return None


def _decode(path: Path) -> np.ndarray:
    if path.suffix.lower() == ".tga":
        return np.asarray(bc.decode_tga(path.read_bytes()))
    return np.asarray(Image.open(path).convert("RGBA"))


def _issue(level: str, code: str, msg: str) -> dict:
    return {"level": level, "code": code, "msg": msg}


_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", re.I
)


def _uuid_ok(value) -> bool:
    """RFC 4122 三段 shape：version 位 1–5、variant 位 8/9/a/b。

    基岩解析 manifest 时按这个形状校验，不合规就当没有 uuid。
    """
    return bool(_UUID_RE.match(str(value or "").strip()))


def verify_pack(out_dir: Path | str, samples: int = 8, progress=None) -> dict:
    """扫一遍产物，返回 {ok, counts, issues, samples, text}。"""
    out = Path(out_dir)
    issues: list[dict] = []
    rows: list[dict] = []
    text: list[str] = []
    counts = {"color": 0, "mers": 0, "normal": 0, "texture_set": 0, "checked": 0}

    if not out.is_dir():
        return {"ok": False, "counts": counts,
                "issues": [_issue("fail", "no_dir", f"输出目录不存在：{out}")],
                "samples": [], "text": [f"输出目录不存在：{out}"]}

    # ---- manifest.json
    mf = out / "manifest.json"
    if not mf.is_file():
        issues.append(_issue("fail", "no_manifest", "缺 manifest.json，基岩不会认这个包"))
    else:
        try:
            data = json.loads(mf.read_text(encoding="utf-8"))
        except ValueError as exc:
            data = None
            issues.append(_issue("fail", "bad_manifest", f"manifest.json 解析失败：{exc}"))
        if isinstance(data, dict):
            if "pbr" not in (data.get("capabilities") or []):
                issues.append(_issue("fail", "no_pbr_cap",
                                     "manifest.json 缺 capabilities:[\"pbr\"]，PBR 管线不会启用"))
            ver = (data.get("header") or {}).get("version")
            if not (isinstance(ver, list) and len(ver) == 3):
                issues.append(_issue("warn", "bad_version", f"manifest version 不是三段式：{ver}"))
            else:
                text.append(f"manifest 版本 {'%d.%d.%d' % tuple(ver)}")
            # uuid 必须符合 RFC 4122 的版本/变体位，否则基岩把它当成 new UUID(0,0)：
            # 界面上就是一整套「未知资源包名称 / 描述 / ID / 版本」，导入等于失败
            # （基岩原句：Provided element is not a valid UUID in pack manifest.）
            uuids = [("header", (data.get("header") or {}).get("uuid"))]
            for i, mod in enumerate(data.get("modules") or []):
                uuids.append((f"modules[{i}]", (mod or {}).get("uuid")))
            for where, val in uuids:
                if _uuid_ok(val):
                    continue
                issues.append(_issue("fail", "bad_uuid",
                                     f"manifest {where}.uuid 不是合法 UUID（版本/变体位不合规，"
                                     f"基岩会判成未知资源包）：{val}"))
            if uuids and all(_uuid_ok(v) for _w, v in uuids):
                text.append("manifest uuid 合规")

    # ---- 文件普查
    all_files = [p for p in out.rglob("*") if p.is_file()]
    for p in all_files:
        low = p.name.lower()
        if low.endswith("_mers.tga"):
            counts["mers"] += 1
        elif low.endswith(("_normal.tga", "_normal.png")):
            counts["normal"] += 1
        elif p.suffix.lower() in (".png", ".tga", ".jpg") and "textures" in p.parts:
            counts["color"] += 1

    # ---- 逐份 texture_set 校验（声明了就必须存在）
    ts_files = sorted(out.rglob("*.texture_set.json"))
    counts["texture_set"] = len(ts_files)
    missing = 0
    for i, tsf in enumerate(ts_files, 1):
        if progress is not None and i % 200 == 0:
            progress(i, len(ts_files))
        try:
            spec = json.loads(tsf.read_text(encoding="utf-8"))
        except ValueError:
            issues.append(_issue("fail", "bad_texture_set", f"{tsf.relative_to(out)} 不是合法 JSON"))
            continue
        body = (spec.get("minecraft:texture_set") or {})
        for key, exts in SLOT_KEYS:
            stem = body.get(key)
            if not stem:
                continue
            if _resolve(tsf.parent, str(stem), exts) is None:
                missing += 1
                if missing <= 15:
                    issues.append(_issue(
                        "fail", "missing_texture",
                        f"{tsf.relative_to(out)} 声明的 {key}={stem} 找不到对应文件"))
    if missing > 15:
        issues.append(_issue("fail", "missing_texture", f"……另有 {missing - 15} 处缺失未列出"))

    # ---- 抽样看数值
    if counts["mers"]:
        pool = sorted(out.rglob("*_mers.tga"))
        if samples and samples > 0 and len(pool) > samples:
            step = max(1, len(pool) // samples)
            pool = pool[::step][:samples]
        for mp in pool:
            name = mp.stem[:-5]
            try:
                mers = _decode(mp)
            except Exception as exc:  # noqa: BLE001 — 单张坏不能中断整轮
                issues.append(_issue("fail", "bad_tga", f"{mp.name} 读不出来：{exc}"))
                continue
            color = None
            for ext in ("png", "tga", "jpg"):
                c = mp.with_name(f"{name}.{ext}")
                if c.is_file():
                    color = c
                    break
            row = {"name": name, "size": f"{mers.shape[1]}x{mers.shape[0]}"}
            if color is not None:
                try:
                    csize = Image.open(color).size
                    row["color_size"] = f"{csize[0]}x{csize[1]}"
                    if csize != (mers.shape[1], mers.shape[0]):
                        issues.append(_issue(
                            "fail", "size_mismatch",
                            f"{name}: MERS {row['size']} 与基色 {row['color_size']} 不一致，UV 采样会错位"))
                except OSError:
                    issues.append(_issue("fail", "bad_color", f"{color.name} 读不出来"))
            m, e, r, s = (mers[..., i].astype(float) for i in range(4))
            row.update({
                "metal_pct": round(float((m > 127).mean() * 100), 1),
                "rough_mean": round(float(r.mean()), 1),
                "emis_max": int(e.max()),
                "sss_max": int(s.max()),
            })
            # 法线可能是自写 TGA，也可能勾了「法线用 PNG」——两种都读
            nrm = _resolve(mp.parent, f"{name}_normal", ("tga", "png"))
            if nrm is not None:
                try:
                    n = _decode(nrm).astype(float)
                    z = n[..., 2]
                    row["z_mean"] = round(float(z.mean()), 1)
                    # 倾角：Z 反推（Y 翻转不影响 Z），>60° 的像素多说明法线坏了
                    tilt = np.degrees(np.arccos(np.clip(z / 255.0 * 2.0 - 1.0, -1.0, 1.0)))
                    row["tilt_mean"] = round(float(tilt.mean()), 1)
                    row["tilt_gt60"] = round(float((tilt > 60).mean() * 100), 1)
                    # A = 视差高度：档位太少 POM 就是张平面
                    a = n[..., 3]
                    row["height_levels"] = int(len(np.unique(a.round().astype(np.uint8))))
                    # 同源校验：法线 XY 的梯度幅值应与高度梯度成正比，
                    # 相关系数低 = 法线不是从这张高度生成的（AI 直出的典型症状）
                    h = a / 255.0
                    gh = np.hypot(np.roll(h, -1, 1) - np.roll(h, 1, 1),
                                  np.roll(h, -1, 0) - np.roll(h, 1, 0))
                    gn = np.hypot(n[..., 0] / 255.0 * 2.0 - 1.0,
                                  n[..., 1] / 255.0 * 2.0 - 1.0)
                    if gh.std() > 1e-4 and gn.std() > 1e-4:
                        row["corr"] = round(float(np.corrcoef(gh.ravel(), gn.ravel())[0, 1]), 2)
                    else:
                        row["corr"] = None
                except Exception:  # noqa: BLE001
                    row["z_mean"] = None
            rows.append(row)
            counts["checked"] += 1

            if row["metal_pct"] > 90:
                issues.append(_issue("warn", "metal_heavy",
                                     f"{name}: 金属占比 {row['metal_pct']}%，判定可能过松"))
            if row["rough_mean"] < 3:
                issues.append(_issue("warn", "too_smooth",
                                     f"{name}: 粗糙均值 {row['rough_mean']}，几乎全镜面（查 _s.R 是否存在/反相）"))
            if row.get("z_mean") is not None and row["z_mean"] < 180:
                issues.append(_issue("warn", "normal_flat",
                                     f"{name}: 法线 Z 均值 {row['z_mean']}，可能反向或损坏"))
            if row.get("tilt_mean") is not None and (row["tilt_mean"] > 45 or row["tilt_gt60"] > 10):
                issues.append(_issue(
                    "warn", "normal_steep",
                    f"{name}: 法线平均倾角 {row['tilt_mean']}°（>60° 占 {row['tilt_gt60']}%），"
                    f"表面会像碎石/发糊，查 _n 的 R/G 是否过冲或 B 被当 Z"))
            if row.get("height_levels") is not None and 0 < row["height_levels"] < 16:
                issues.append(_issue(
                    "warn", "height_flat",
                    f"{name}: 高度只有 {row['height_levels']} 档，视差几乎无效（_n 的 A 近乎常量）"))
            if row.get("corr") is not None and row["corr"] < 0.3:
                issues.append(_issue(
                    "warn", "normal_offheight",
                    f"{name}: 法线与高度同源相关系数 {row['corr']}（应 >0.3），"
                    f"这张法线不是从该高度生成的，光照方向与起伏会对不上"))
            if row["metal_pct"] > 50 and row["sss_max"] > 50:
                issues.append(_issue("warn", "metal_and_sss",
                                     f"{name}: 金属 {row['metal_pct']}% 且 SSS max {row['sss_max']}，两者应互斥"))

    if counts["texture_set"] == 0:
        issues.append(_issue("fail", "no_texture_set", "一份 texture_set.json 都没有，基岩不会走 PBR"))
    if counts["color"] and counts["texture_set"] * 1.0 < counts["color"] * 0.5:
        issues.append(_issue("warn", "few_texture_set",
                             f"基色 {counts['color']} 张，texture_set 只有 {counts['texture_set']} 份"))

    fails = [i for i in issues if i["level"] == "fail"]
    warns = [i for i in issues if i["level"] == "warn"]
    text.insert(0, f"产物：基色 {counts['color']} / MERS {counts['mers']} / 法线 {counts['normal']} / "
                   f"texture_set {counts['texture_set']}")
    return {"ok": not fails, "counts": counts, "issues": issues,
            "samples": rows, "text": text, "fails": len(fails), "warns": len(warns)}


def report_lines(result: dict) -> list[str]:
    """把结果整理成能直接打进日志的行。"""
    lines = list(result.get("text") or [])
    for row in result.get("samples") or []:
        lines.append(f"抽检 {row['name']}: {row.get('size')} 金属 {row.get('metal_pct')}% "
                     f"粗糙 {row.get('rough_mean')} 发光 {row.get('emis_max')} "
                     f"SSS {row.get('sss_max')} Z {row.get('z_mean')}")
    for issue in result.get("issues") or []:
        mark = "✗" if issue["level"] == "fail" else "!"
        lines.append(f"{mark} {issue['msg']}")
    if not result.get("issues"):
        lines.append("自检通过：结构完整、抽样数值在常见区间")
    return lines
