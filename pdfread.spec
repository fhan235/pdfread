# PyInstaller 打包配置
#
# 构建:
#   pyinstaller pdfread.spec
#
# 产物:
#   Windows  dist/pdfread.exe
#   macOS    dist/pdfread.app
#   Linux    dist/pdfread

import importlib.util
import sys
from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
)

BASE = Path(SPECPATH)
IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"

# 前端资源必须打进去, 运行时通过 sys._MEIPASS 定位
datas = [(str(BASE / "src" / "pdfread" / "static"), "pdfread/static")]
# 窗口/任务栏图标(运行时按平台取 ico/png)
datas += [(str(BASE / "assets" / "icon.ico"), "assets"),
          (str(BASE / "assets" / "icon.png"), "assets")]
# pywebview 的 js 资产与平台后端
datas += collect_data_files("webview")
datas += [(str(BASE / "CHANGELOG.md"), "pdfread")]

# PyMuPDF 带 C 扩展, 显式收集其动态库
binaries = collect_dynamic_libs("pymupdf")

hiddenimports = [
    "pdfread.server",
    "pdfread.extract",
    "pdfread.translate",
    "pdfread.paths",
    "pdfread.settings",
    "pdfread.app",
    "pdfread.updater",
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
    "multipart",
]
# pywebview 各平台后端(winforms/cocoa/gtk/qt), 全部收集
hiddenimports += collect_submodules("webview")
# Windows 的 EdgeChromium 后端依赖 pythonnet, 仅在可导入时收集
for mod in ("clr", "clr_loader", "pythonnet"):
    if importlib.util.find_spec(mod) is not None:
        hiddenimports.append(mod)
# EPUB 解析(惰性导入, 显式声明确保打入包内)
hiddenimports += ["bs4", "soupsieve", "pdfread.epub"]
# macOS: 隐藏子进程 Dock 图标所需的 pyobjc 框架
if IS_MAC:
    hiddenimports += ["ApplicationServices", "AppKit", "pdfread._macos"]

# 剔除无用大件, 显著减小体积
excludes = [
    "tkinter.test", "test", "unittest", "pydoc_data",
    "numpy", "pandas", "matplotlib", "scipy", "PIL",
    "IPython", "notebook", "setuptools", "pip",
]

a = Analysis(
    [str(BASE / "launcher.py")],
    pathex=[str(BASE / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

# 仅 macOS / Windows 支持应用图标参数；Linux 不传 icon，避免构建器差异。
icon = None
if IS_MAC:
    candidate = BASE / "assets" / "icon.icns"
elif IS_WIN:
    candidate = BASE / "assets" / "icon.ico"
else:
    candidate = None
if candidate and candidate.is_file():
    icon = str(candidate)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="pdfread",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,          # 不弹控制台窗口
    disable_windowed_traceback=False,
    argv_emulation=IS_MAC,  # macOS 支持把文件拖到图标上打开
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="pdfread",
)

if IS_MAC:
    app = BUNDLE(
        coll,
        name="pdfread.app",
        icon=icon,
        bundle_identifier="io.github.fhan235.pdfread",
        info_plist={
            "CFBundleName": "pdfread",
            "CFBundleDisplayName": "PDF 对照阅读器",
            "CFBundleShortVersionString": "1.6.0",
            "CFBundleVersion": "1.6.0",
            "NSHighResolutionCapable": True,
            # 后台服务型应用, 不在 Dock 常驻图标可改为 True
            "LSBackgroundOnly": False,
            "LSMinimumSystemVersion": "11.0",
        },
    )
