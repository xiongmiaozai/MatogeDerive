#!/bin/bash
# MatogeDerive 启动器（macOS）
# 双击运行；首次需在终端执行一次：chmod +x "启动 MatogeDerive.command"
cd "$(dirname "$0")" || exit 1

if command -v python3 >/dev/null 2>&1; then
  PY=python3
else
  echo "未找到 python3，请先安装 Python 3.9+（python.org 或 brew install python）"
  read -r -p "按回车关闭窗口"
  exit 1
fi

if ! "$PY" -c "import PySide6" >/dev/null 2>&1; then
  echo "PySide6 未安装，正在安装（约 200MB，仅需一次）…"
  "$PY" -m pip install --user PySide6 || {
    echo "安装失败。可手动执行：$PY -m pip install --user PySide6"
    read -r -p "按回车关闭窗口"
    exit 1
  }
fi

if ! "$PY" -c "import PIL" >/dev/null 2>&1; then
  echo "缺少 Pillow，正在安装…"
  "$PY" -m pip install --user Pillow
fi

exec "$PY" derive_app.py
