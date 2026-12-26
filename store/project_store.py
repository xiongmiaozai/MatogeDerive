"""项目清单：一个源包 = 一个项目，配置跟着项目走。

数据落在 `projects.json`（和工具同目录，用户可读可备份）。每项记录源包、
输出位置、目标分辨率、线程/快路径、元数据与该项目自己的「不缩放」规则，
以及上一次派生结果摘要——这些是「选一次就不用再选」的部分。

设计口径：
- 同一源包目录只允许一个项目（id = 源绝对路径小写后的 sha1 前 10 位），
  重复添加会直接返回已有项目，避免两个卡片抢同一份清单。
- 删除项目只从清单里摘掉记录，**不碰源包和派生包的文件**。
- 危险开关（强制重建 / prune）不进项目，永远每次手勾。
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
if __package__ in (None, ""):  # 直接以脚本方式跑（python core/xxx.py）时先把根补进 sys.path
    import sys as _sys0
    from pathlib import Path as _p0
    _sys0.path.insert(0, str(_p0(__file__).resolve().parent.parent))

from paths import ROOT  # noqa: E402  包化后统一用根锚点

HERE = ROOT
PROJECT_FILE = HERE / "projects.json"
LEGACY_KEEP_FILE = HERE / "keep_rules.json"

DEFAULTS = {
    "dest": "",
    "target": 256,
    "source_resolution": 0,
    "brand": "Matoge_Hibiki",
    "version": "1.2",
    "range": "1.14-26.3",
    "pack_format": 15,
    "min_format": 65,
    "max_format": 97,
    "keep_rules": [],
    "last_run": None,
}

# 2026-12-24 起线程数与快路径归全局设置（settings_store.py）：它们是机器属性，
# 跟具体包无关。老项目里残留的这两个键在 _normalize 里直接丢掉。
LEGACY_GLOBAL_KEYS = ("workers", "fast")


def project_id(source: Path) -> str:
    key = str(source.resolve()).lower()
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]


def new_project(source: Path, name: str = "", **overrides) -> dict:
    project = {
        "id": project_id(source),
        "name": name or source.name,
        "source": str(source),
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    project.update(DEFAULTS)
    project.update({k: v for k, v in overrides.items() if v is not None})
    return project


class ProjectStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or PROJECT_FILE
        self.projects: list[dict] = []
        # 老版本按项目存的全局项（workers / fast）。load 时先抄出来，由界面
        # 决定是否迁进 settings.json，然后 normalize 会把它们从项目里丢掉。
        self.legacy_globals: dict = {}
        self.load()

    # ------------------------------------------------------------ io
    def load(self) -> list[dict]:
        data = {}
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                data = {}
        items = data.get("projects") if isinstance(data, dict) else data
        items = [p for p in (items or []) if isinstance(p, dict)]
        self.legacy_globals = {}
        for raw in items:
            for key in LEGACY_GLOBAL_KEYS:
                if key in raw and key not in self.legacy_globals:
                    self.legacy_globals[key] = raw[key]
        self.projects = [self._normalize(p) for p in items]
        return self.projects

    def save(self) -> None:
        payload = {"version": 1, "projects": self.projects}
        try:
            self.path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        except OSError as exc:  # 存不进去不该让界面崩，但要能看见
            print(f"[projects] 保存失败：{exc}")

    @staticmethod
    def _normalize(project: dict) -> dict:
        out = dict(DEFAULTS)
        out.update({k: v for k, v in project.items() if v is not None})
        for key in LEGACY_GLOBAL_KEYS:  # 已迁到全局设置，项目里不再保留
            out.pop(key, None)
        out.setdefault("id", "")
        out.setdefault("name", Path(str(out.get("source", ""))).name)
        out.setdefault("source", "")
        out.setdefault("created", "")
        if not isinstance(out.get("keep_rules"), list):
            out["keep_rules"] = []
        return out

    # ------------------------------------------------------------ crud
    def get(self, pid: str) -> dict | None:
        for project in self.projects:
            if project.get("id") == pid:
                return project
        return None

    def find_by_source(self, source: Path) -> dict | None:
        pid = project_id(source)
        return self.get(pid)

    def add(self, source: Path, name: str = "", **overrides) -> dict:
        """同一目录已存在就直接返回既有项目（保留它原来的配置）。"""
        existing = self.find_by_source(source)
        if existing:
            return existing
        project = new_project(source, name=name, **overrides)
        self.projects.append(project)
        self.save()
        return project

    def update(self, project: dict) -> None:
        project.pop("_dirty", None)
        for index, item in enumerate(self.projects):
            if item.get("id") == project.get("id"):
                self.projects[index] = dict(project)
                break
        else:
            self.projects.append(dict(project))
        self.save()

    def remove(self, pid: str) -> bool:
        before = len(self.projects)
        self.projects = [p for p in self.projects if p.get("id") != pid]
        if len(self.projects) != before:
            self.save()
            return True
        return False

    def touch(self, project: dict, stats: dict) -> None:
        project["last_run"] = {
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "target": stats.get("target"),
            "new_changed": stats.get("new_changed"),
            "elapsed": stats.get("elapsed_seconds"),
            "destination": stats.get("destination", ""),
        }
        self.update(project)

    # ------------------------------------------------------------ migrate
    def seed_from_defaults(self, default_source: Path, template: dict | None = None) -> dict | None:
        """首次运行：把原来的默认母包 + 全局 keep_rules.json 变成一个项目。

        这样升级到项目制之后，之前配好的「不缩放」规则不会凭空消失。
        `template` 给的是「新项目默认」（settings.json），首次种项目也按它来。
        """
        if self.projects or not default_source.is_dir():
            return None
        rules: list[str] = []
        if LEGACY_KEEP_FILE.exists():
            try:
                data = json.loads(LEGACY_KEEP_FILE.read_text(encoding="utf-8"))
                raw = data.get("rules") if isinstance(data, dict) else data
                rules = [str(r) for r in (raw or [])]
            except (json.JSONDecodeError, OSError):
                rules = []
        overrides = {k: v for k, v in (template or {}).items() if v is not None}
        if rules:
            overrides["keep_rules"] = rules   # 旧规则优先于模板
        project = self.add(default_source, **overrides)
        return project
