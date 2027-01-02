# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onefile spec для manager_services.

Шаблоны/статика/supervisor упаковываются внутрь exe; рабочие каталоги
(.env, data/, logs/, knowledge/, plugins/, ai_tools/, tools/) создаются и
читаются рядом с exe (см. app_paths.py).
"""

import sys

from PyInstaller.building.splash import Splash
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

hiddenimports = (
    collect_submodules("plugins")
    + collect_submodules("ai.tools")
    + collect_submodules("logscan")
    + collect_submodules("rag")
    + collect_submodules("ai")
    + collect_submodules("application")
    + collect_submodules("installer")
    + collect_submodules("desktop")
    + collect_submodules("web")
    + collect_submodules("webview")
    # SQLAlchemy async-диалект делает __import__("aiosqlite") динамически,
    # статический анализ PyInstaller его не видит.
    + ["aiosqlite"]
)

datas = [
    ("web/templates", "web/templates"),
    ("web/admin_templates", "web/admin_templates"),
    ("web/static", "web/static"),
    ("assets/icon.png", "assets"),
    ("assets/icon.ico", "assets"),
    ("supervisor", "supervisor"),
    ("observability/prometheus.yml", "observability"),
    ("observability/alerts.yml", "observability"),
    ("knowledge", "knowledge"),
]

# SQLAdmin грузит шаблоны/статику/переводы через PackageLoader и StaticFiles
# из собственного пакета — без этих данных frozen-exe падает на setup_admin().
datas += collect_data_files("sqladmin")

a = Analysis(
    ["run.py"],
    pathex=["."],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

# Окно загрузки, которое bootloader показывает сразу при старте exe — ещё до
# распаковки onefile (долгий первый запуск не выглядит зависанием).
# На macOS Splash не поддерживается; дочерние процессы/CLI его подавляют
# переменной PYINSTALLER_SUPPRESS_SPLASH_SCREEN=1.
exe_args = [pyz, a.scripts]
if sys.platform != "darwin":
    splash = Splash(
        "assets/splash.png",
        binaries=a.binaries,
        datas=a.datas,
        always_on_top=True,
        center="primary",
    )
    exe_args.append(splash)
    # PyInstaller 6.22: Splash хранит Tcl/Tk зависимости в .binaries, а EXE
    # подмешивает только .dependencies — добавляем их явной TOC-таблицей.
    exe_args.append(splash.binaries)
exe_args += [a.binaries, a.datas, []]

exe = EXE(
    *exe_args,
    name="manager_services",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    # Скрывать консоль ранним bootloader-ом, если она создана для самого exe
    # (двойной клик -> desktop). При запуске из cmd/PowerShell консоль остаётся.
    hide_console="hide-early",
    icon="assets/icon.ico",
)
