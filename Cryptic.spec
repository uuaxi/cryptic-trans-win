# -*- mode: python ; coding: utf-8 -*-
"""Cryptic 翻译助手 V1.2.4 · PyInstaller 打包规格

设计要点：
1. onedir 布局（非 onefile）：启动即开、不向 %TEMP% 解压百 MB、显著降低杀软启发式误报
2. UPX 全关：压缩壳是 AV 误报头号诱因，且大体积 Qt DLL 压缩后首启解压拖慢
3. 只收 QtCore/QtGui/QtWidgets 及其依赖，排除 WebEngine/Multimedia/Quick/Sql 等未使用模块
4. assets 随包（品牌图标），data/ 由程序在 exe 同级自动创建（便携优先，不可写回落 APPDATA）
5. 版本资源完整填充，属性页不再是空白
"""
import os
import sys



# --- 构建环境兼容补丁 -------------------------------------------------------
# 当前构建宿主的 C 运行时缺少 crealf 符号，PyInstaller 6.x 的 isolated 子进程
# 在 hook 目录发现阶段会被系统直接终止（exit code 0x80000000）。
# 这里把该步骤替换为同等的进程内实现，行为与上游一致，不影响产物内容。
import PyInstaller.building.build_main as _bm


def _discover_hook_directories_inproc():
    from PyInstaller.compat import importlib_metadata
    from PyInstaller.depend.analysis import (HOOK_PRIORITY_CONTRIBUTED_HOOKS,
                                             HOOK_PRIORITY_UPSTREAM_HOOKS)
    from PyInstaller.log import logger

    entry_points = importlib_metadata.entry_points(group="pyinstaller40", name="hook-dirs")
    entry_points = sorted(entry_points, key=lambda x: x.module.startswith("_pyinstaller_hooks_contrib"))

    hook_directories = []
    for entry_point in entry_points:
        try:
            hook_directory_entries = entry_point.load()()
        except Exception as exc:
            logger.warning("discover_hook_directories: skipped %s (%s)", entry_point, exc)
            continue
        location_priority = (
            HOOK_PRIORITY_CONTRIBUTED_HOOKS
            if entry_point.module.startswith("_pyinstaller_hooks_contrib") else HOOK_PRIORITY_UPSTREAM_HOOKS
        )
        hook_directories.extend([(item, location_priority) for item in hook_directory_entries])
    return hook_directories


_bm.discover_hook_directories = _discover_hook_directories_inproc
# --- 补丁结束 ---------------------------------------------------------------

# OCR 组件装配策略：
#   默认 false —— 正常 Windows 构建机直接由 PyInstaller 的 hook 收集 numpy/onnxruntime 等。
#   置 "1" 时改为「排除 hook + 构建后手动原子复制」——用于 hook 分析进程无法 import numpy
#   的宿主（例如某些 Wine / 受限 CI 环境会因缺 ucrtbase.crealf 直接中止）。
#   手动装配后请运行 `Cryptic翻译助手.exe --diagnose` 确认组件全部就绪。
SKIP_OCR_HOOKS = os.environ.get("CRYPTIC_SKIP_OCR_HOOKS", "") == "1"

APP_NAME = "Cryptic翻译助手"
APP_VERSION_TUPLE = (1, 2, 4, 0)  # 与 ADDIN/版本资源对应
VERSION_STR = "1.2.4.0"

datas = [("assets", "assets")]

# rapidocr 自带 onnx 模型与配置文件，必须随包。
# 这里遍历文件系统直接收集，不 import 该包（避免在构建宿主上触发 numpy 初始化）。
_rapid_root = os.path.join(sys.prefix, "Lib", "site-packages", "rapidocr_onnxruntime")
if os.path.isdir(_rapid_root) and not SKIP_OCR_HOOKS:
    _KEEP_EXT = (".onnx", ".yaml", ".yml", ".json", ".txt", ".dict", ".ttf", ".bin", ".cfg")
    for _root, _dirs, _files in os.walk(_rapid_root):
        for _f in _files:
            if not _f.lower().endswith(_KEEP_EXT):
                continue
            _src = os.path.join(_root, _f)
            _rel = os.path.relpath(_root, _rapid_root)
            _dest = "rapidocr_onnxruntime" if _rel == "." else os.path.join("rapidocr_onnxruntime", _rel)
            datas.append((_src, _dest))

hiddenimports = [
    "cryptography.hazmat.primitives.asymmetric.ed25519",
]
if not SKIP_OCR_HOOKS:
    hiddenimports += [
        "rapidocr_onnxruntime",
        "onnxruntime",
        "onnxruntime.capi",
        "onnxruntime.capi._pybind_state",
        "shapely",
        "pyclipper",
        "cv2",
    ]

EXCLUDES = [
    # SKIP_OCR_HOOKS 模式下这些包由 build 脚本手动装配（见文件头说明）
    *([] if not SKIP_OCR_HOOKS else [
        "numpy", "numpy.libs", "onnxruntime", "rapidocr_onnxruntime",
        "cv2", "shapely", "shapely.libs", "pyclipper", "tqdm",
    ]),
    # 未使用的 Qt 模块（体积大头）
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuick3D",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuickControls2",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DExtras",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtNetworkAuth",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtPositioning",
    "PySide6.QtLocation",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtSerialBus",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtUiTools",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtStateMachine",
    "PySide6.QtTextToSpeech",
    "PySide6.QtWebSockets",
    "PySide6.QtHttpServer",
    "PySide6.QtSpatialAudio",
    # 与桌面端无关的第三方
    "tkinter",
    "_tkinter",
    "matplotlib",
    "scipy",
    "pandas",
    "IPython",
    "jupyter",
    "notebook",
    "pytest",
    "pip",
    "setuptools",
    "wheel",
    "pydoc_data",
    "lib2to3",
    "unittest",
]

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="assets/cryptic.ico",
    version="version_info.txt",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=f"{APP_NAME}_{VERSION_STR}",
)
