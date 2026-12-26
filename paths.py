# -*- coding: utf-8 -*-
"""路径锚点：全项目只有这里算一次根目录。

包化（2026-12-26）后各模块分散在 core / ui / store 里，`Path(__file__).parent`
会指到子目录，所以凡是找 `bedrock_data.json`、`projects.json`、`settings.json`、
`manifests/` 这类「跟软件放在一起」的文件，一律用 `ROOT / "xxx"`。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# 常用子目录
PROJECTS_DIR = ROOT / "项目"
LOGS_DIR = ROOT / "logs"
MANIFESTS_DIR = ROOT / "manifests"
REPORTS_DIR = ROOT / "reports"

__all__ = ["ROOT", "PROJECTS_DIR", "LOGS_DIR", "MANIFESTS_DIR", "REPORTS_DIR"]
