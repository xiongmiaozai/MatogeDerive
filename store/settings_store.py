"""全局设置：跨项目共用的偏好 + 新项目默认模板。

存在 `settings.json`（和工具同目录，纯文本、可备份、可手改）。设计口径：

- 只放**跟具体包无关**的东西。源包、输出位置、目标分辨率、不缩放规则是项目
  属性，归 `projects.json`（见 project_store.py），这里一个都不重复。
- 线程数、快路径以前按项目记忆，实际是机器属性——2026-12-24 迁到这里，
  迁移逻辑在 derive_app.MainWindow._migrate_global_settings()。
- 危险开关（强制重建 / prune）不在这里，永远是详情页临时勾选。
- 主题不在这里：那是 Qt 层偏好，继续走 QSettings（跨平台一致）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
if __package__ in (None, ""):  # 直接以脚本方式跑（python core/xxx.py）时先把根补进 sys.path
    import sys as _sys0
    from pathlib import Path as _p0
    _sys0.path.insert(0, str(_p0(__file__).resolve().parent.parent))

from paths import ROOT  # noqa: E402  包化后统一用根锚点


def app_dir() -> Path:
    """软件自己的目录：源码跑 = 本文件所在目录；打包成 exe = 可执行文件所在目录。

    这样整个文件夹解压到任何位置（U 盘、别的盘、别人机器），默认路径都跟着走，
    不会指向开发机上的绝对路径。
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return ROOT


HERE = app_dir()
SETTINGS_FILE = HERE / "settings.json"


def app_default_project_root() -> str:
    """出厂默认保存地址：<软件目录>\\项目（跟着软件走，解压到哪都成立）。"""
    return str(HERE / "项目")


def app_default_bedrock_publish() -> str:
    """基岩包的发布落点：沿开发盘结构往上找 `03_材质工作区\\发布`，在里面单开 bedrock。

    软件放在 `<开发根>\\05_工具\\多分辨率转化` 时，落点是
    `<开发根>\\03_材质工作区\\发布\\bedrock`，和 Java 材质包按版本分目录的习惯对齐
    （基岩侧再按 PACK_FORMAT 分，如 `bedrock\\1.21.30`）。软件被拷到别处、找不到
    开发盘结构时退化成 `<软件目录>\\发布\\bedrock`，不写死开发机的绝对路径。
    """
    for parent in (HERE.parent, HERE.parent.parent, HERE.parent.parent.parent):
        if (parent / "03_材质工作区" / "发布").is_dir():
            return str(parent / "03_材质工作区" / "发布" / "bedrock")
    return str(HERE / "发布" / "bedrock")


def effective_project_root(value=None) -> str:
    """实际生效的默认保存地址：设置里填了就用它，留空 = 跟随软件目录\\项目。"""
    text = str(value or "").strip()
    return text or app_default_project_root()

PROJECT_TEMPLATE_DEFAULTS = {
    "target": 256,
    "brand": "Matoge_Hibiki",
    "version": "1.2",
    "range": "1.14-26.3",
    "pack_format": 15,
    "min_format": 65,
    "max_format": 97,
    "keep_rules": [],
}

DEFAULTS = {
    "workers": 0,            # 0 = 自动（CPU 核数，上限 8）
    "fast": True,            # 快路径：大小 + mtime 未变就跳过哈希
    "autosave_log": True,    # 每次派生自动落一份日志
    "log_keep": 50,          # 保留最近 N 份日志，0 = 不清理
    "after_run": "none",     # none | open（派生完成后打开输出目录）
    "pack_zip": False,       # 派生完成后自动把输出目录打包成 zip（能直接丢进 resourcepacks）
    "start_behavior": "hub", # hub | last（启动时打开上次的项目）
    "last_project": "",      # 上次打开的项目 id，给 start_behavior=last 用
    "project_template": PROJECT_TEMPLATE_DEFAULTS,
    # 默认保存位置：三项都留空时，行为与以前完全一致（输出落在源包同级/发布目录）
    "default_project_root": "",  # 新项目的「项目文件夹」父目录：<这里>\<项目名>；留空 = <软件目录>\项目
    "default_derive_out": "",    # 尺寸转化默认输出；留空且有项目文件夹时用 <项目文件夹>\尺寸转化
    "default_migrate_out": "",   # 版本转化默认输出；留空且有项目文件夹时用 <项目文件夹>\版本转化
    "default_bedrock": "",      # 基岩转换默认输出；留空且有项目文件夹时用 <项目文件夹>\基岩转化
    # 基岩版开发包目录（development_resource_packs）：转完点「装到基岩」就复制到这
    "default_bedrock_install": "",
    # 发布落点：点「发布」把产物 + .mcpack 归档到这；留空 = app_default_bedrock_publish()
    "default_bedrock_publish": "",
}


def _as_bool(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "开")
    if value is None:
        return default
    return bool(value)


def _as_int(value, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


class SettingsStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or SETTINGS_FILE
        self.data: dict = {}
        self.load()

    # ------------------------------------------------------------ io
    def load(self) -> dict:
        raw = {}
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                raw = {}
        if not isinstance(raw, dict):
            raw = {}
        self.data = self._normalize(raw)
        return self.data

    def save(self) -> None:
        payload = {"version": 1, **self.data}
        try:
            self.path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        except OSError as exc:  # 存不进去不该让界面崩
            print(f"[settings] 保存失败：{exc}")

    @staticmethod
    def _normalize(raw: dict) -> dict:
        out = dict(DEFAULTS)
        out["project_template"] = dict(PROJECT_TEMPLATE_DEFAULTS, keep_rules=[])

        workers = _as_int(raw.get("workers"), DEFAULTS["workers"], 0, 64)
        fast = _as_bool(raw.get("fast"), DEFAULTS["fast"])
        autosave = _as_bool(raw.get("autosave_log"), DEFAULTS["autosave_log"])
        pack_zip = _as_bool(raw.get("pack_zip"), DEFAULTS["pack_zip"])
        log_keep = _as_int(raw.get("log_keep"), DEFAULTS["log_keep"], 0, 5000)

        after_run = str(raw.get("after_run") or DEFAULTS["after_run"])
        if after_run not in ("none", "open"):
            after_run = DEFAULTS["after_run"]
        start = str(raw.get("start_behavior") or DEFAULTS["start_behavior"])
        if start not in ("hub", "last"):
            start = DEFAULTS["start_behavior"]

        tpl_raw = raw.get("project_template")
        if isinstance(tpl_raw, dict):
            tpl = out["project_template"]
            tpl["target"] = _as_int(tpl_raw.get("target"), PROJECT_TEMPLATE_DEFAULTS["target"], 16, 8192)
            for key in ("brand", "version", "range"):
                value = tpl_raw.get(key)
                if isinstance(value, str) and value.strip():
                    tpl[key] = value.strip()
            tpl["pack_format"] = _as_int(tpl_raw.get("pack_format"), PROJECT_TEMPLATE_DEFAULTS["pack_format"], 1, 999)
            tpl["min_format"] = _as_int(tpl_raw.get("min_format"), PROJECT_TEMPLATE_DEFAULTS["min_format"], 1, 999)
            tpl["max_format"] = _as_int(tpl_raw.get("max_format"), PROJECT_TEMPLATE_DEFAULTS["max_format"], 1, 999)
            rules = tpl_raw.get("keep_rules")
            if isinstance(rules, list):
                tpl["keep_rules"] = [str(r).strip() for r in rules if str(r).strip()]

        out.update(
            workers=workers,
            fast=fast,
            autosave_log=autosave,
            log_keep=log_keep,
            after_run=after_run,
            pack_zip=pack_zip,
            start_behavior=start,
            last_project=str(raw.get("last_project") or ""),
        )
        for key in ("default_project_root", "default_derive_out", "default_migrate_out", "default_bedrock",
                    "default_bedrock_install", "default_bedrock_publish"):
            out[key] = str(raw.get(key) or "").strip()
        return out

    # ------------------------------------------------------------ 默认保存地址
    def project_root(self) -> str:
        """设置里留空 = 跟随软件目录\\项目（见 effective_project_root）。"""
        return effective_project_root(self.data.get("default_project_root"))

    # ------------------------------------------------------------ access
    def get(self, key: str, default=None):
        if key in self.data:
            return self.data[key]
        return DEFAULTS.get(key) if default is None else default

    def update(self, mapping: dict) -> None:
        self.data.update(mapping)
        self.data = self._normalize(self.data)
        self.save()

    def set(self, key: str, value) -> None:
        self.update({key: value})

    # ------------------------------------------------------------ template
    def template(self) -> dict:
        """新项目默认模板（可直接展开成 ProjectStore.add 的 overrides）。"""
        return dict(self.data.get("project_template") or PROJECT_TEMPLATE_DEFAULTS)

    def set_template(self, template: dict) -> None:
        self.data["project_template"] = dict(template)
        self.data = self._normalize(self.data)
        self.save()
