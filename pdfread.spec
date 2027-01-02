# PyInstaller 打包配置
#
# 构建:
#   pyinstaller pdfread.spec
#
# 产物:
#   Windows  dist/pdfread/pdfread.exe
#   macOS    dist/pdfread.app
#   Linux    dist/pdfread

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_dynamic_libs

BASE = Path(SPECPATH)
IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"

# 前端资源必须打进去, 运行时通过 sys._MEIPASS 定位
datas = [(str(BASE / "src" / "pdfread" / "static"), "pdfread/static")]
# PNG 兼作网页图标。pywebview 自带的 hook 会收集 JS 和 Windows 所需的 DLL。
datas += [(str(BASE / "assets" / "icon.png"), "assets")]
if IS_WIN:
    datas += [(str(BASE / "assets" / "icon.ico"), "assets")]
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
    "_cffi_backend",  # PyNaCl 的原生扩展在运行时加载
]
if IS_WIN:
    hiddenimports += ["clr", "clr_loader", "pythonnet"]
# EPUB 解析(惰性导入, 显式声明确保打入包内)
hiddenimports += ["bs4", "soupsieve", "pdfread.epub"]
# macOS: 隐藏子进程 Dock 图标所需的 pyobjc 框架
if IS_MAC:
    hiddenimports += ["ApplicationServices", "AppKit", "pdfread._macos"]

# 剔除无用大件, 显著减小体积
excludes = [
    "tkinter", "_tkinter", "test", "unittest", "pydoc_data",
    "pytest", "_pytest", "pygments", "PyInstaller",
    # pywebview 的可选 HTTPS 服务也会探测 cryptography；阅读器使用本地 HTTP。
    "cryptography", "webview.platforms.android",
    "numpy", "pandas", "matplotlib", "scipy", "PIL",
    "IPython", "notebook", "setuptools", "pip",
]

if not IS_WIN:
    excludes += ["webview.platforms." + name for name in
                 ("win32", "winforms", "edgechromium", "mshtml", "cef")]
if not IS_MAC:
    excludes.append("webview.platforms.cocoa")
if IS_MAC or IS_WIN:
    excludes += ["webview.platforms.gtk", "webview.platforms.qt"]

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
    strip=sys.platform == "linux",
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
            "CFBundleShortVersionString": "1.6.2",
            "CFBundleVersion": "1.6.2",
            "NSHighResolutionCapable": True,
            # 后台服务型应用, 不在 Dock 常驻图标可改为 True
            "LSBackgroundOnly": False,
            "LSMinimumSystemVersion": "11.0",
        },
    )
