# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onefile spec для manager_services.

Шаблоны/статика/supervisor упаковываются внутрь exe; рабочие каталоги
(.env, data/, logs/, knowledge/, plugins/, ai_tools/, tools/) создаются и
читаются рядом с exe (см. app_paths.py).
"""

from PyInstaller.utils.hooks import collect_submodules

hiddenimports = (
    collect_submodules("plugins")
    + collect_submodules("ai.tools")
    + collect_submodules("logscan")
    + collect_submodules("rag")
    + collect_submodules("ai")
    + collect_submodules("application")
    + collect_submodules("installer")
)

datas = [
    ("web/templates", "web/templates"),
    ("web/admin_templates", "web/admin_templates"),
    ("web/static", "web/static"),
    ("supervisor", "supervisor"),
    ("observability/prometheus.yml", "observability"),
    ("observability/alerts.yml", "observability"),
    ("knowledge", "knowledge"),
]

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

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="manager_services",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    icon="assets/icon.ico",
)
