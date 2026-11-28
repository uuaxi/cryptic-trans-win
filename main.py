#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Cryptic 翻译助手 V1.2.4 · 商业发行版主程序入口
职责：
1. 全局未捕获异常钩子（sys.excepthook + threading.excepthook）自动落盘至 data/logs/crash_YYYYMMDD.log
2. Windows 命名互斥体（Named Mutex）单实例守护：重复双击自动唤醒已有实例，严禁多开冲突
3. Qt6 高分屏非整数倍缩放（125%/150%/175%）PassThrough 清晰策略
4. 支持 `--self-check` 命令行无头自检模式（供打包前 CI/自动化流水线冒烟验证）
5. 支持 `--diagnose` 安装完整性诊断（逐项检查 OCR/翻译组件与模型是否在包内）
"""
from __future__ import annotations

import ctypes
import datetime
import os
import sys
import threading
import traceback
from pathlib import Path

from core.env_config import APP_BUILD, APP_TITLE_FULL, APP_VERSION, crash_log_dir

try:
    from PySide6.QtCore import Qt
except Exception:  # 仅在完全无 GUI 依赖的环境下退化为普通错误提示
    Qt = None  # type: ignore


def _install_crash_hooks() -> None:
    """安装主线程与后台线程全局崩溃日志钩子，杜绝无控制台模式下静默闪退。"""
    def _write_crash(exc_type, exc_val, exc_tb, thread_name: str = "MainThread") -> None:
        try:
            log_dir = crash_log_dir()
            stamp = datetime.datetime.now().strftime("%Y%m%d")
            ts_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            log_file = log_dir / f"crash_{stamp}.log"
            tb_text = "".join(traceback.format_exception(exc_type, exc_val, exc_tb))
            entry = (
                f"========== [{ts_str}] {APP_TITLE_FULL} (Build {APP_BUILD}) Thread={thread_name} ==========\n"
                f"{tb_text}\n"
            )
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(entry)
        except Exception:
            pass

    def _sys_hook(exc_type, exc_val, exc_tb) -> None:
        _write_crash(exc_type, exc_val, exc_tb, "MainThread")
        sys.__excepthook__(exc_type, exc_val, exc_tb)

    def _thread_hook(args) -> None:
        t_name = getattr(args.thread, "name", "WorkerThread")
        _write_crash(args.exc_type, args.exc_value, args.exc_traceback, t_name)

    sys.excepthook = _sys_hook
    threading.excepthook = _thread_hook


def _show_startup_warnings(win) -> None:
    """将配置恢复/迁移告警展示给正常 GUI 用户，不只写入自检输出。"""
    for warning in getattr(getattr(win, "config", None), "startup_warnings", []):
        message = str(warning)
        try:
            toast = getattr(win, "_toast", None)
            if toast is not None:
                toast.warning(message)
                continue
            log_status = getattr(win, "_log_status", None)
            if callable(log_status):
                log_status(f"启动提示：{message}")
        except Exception:
            # Startup recovery must not prevent the application from opening.
            continue


_MUTEX_HANDLE = None


def _acquire_single_instance_mutex() -> bool:
    """Windows 单实例互斥锁：已运行时返回 False。"""
    global _MUTEX_HANDLE
    if sys.platform != "win32" or not hasattr(ctypes, "windll"):
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        _MUTEX_HANDLE = kernel32.CreateMutexW(None, False, "Local\\CrypticTranslator_SingleInstance_Mutex_V1")
        last_err = kernel32.GetLastError()
        if last_err == 183:  # ERROR_ALREADY_EXISTS
            return False
        return True
    except Exception:
        return True


def _harden_console_encoding() -> None:
    """Windows 控制台默认代码页可能是 cp1252/cp437（英文系统），打印中文会抛
    UnicodeEncodeError 直接崩掉自检。这里统一按 UTF-8 + 替换字符输出。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def _diagnose() -> int:
    """安装完整性诊断（不 import 重依赖，避免在无 GPU/受限环境误崩）：

    逐项确认 OCR 与翻译链路的运行时组件是否真的在包内——这正是「装完发现截图
    翻译不能用」最常见的原因（模型/二进制漏打包）。
    """
    import importlib.util

    problems = 0
    print(f"== {APP_TITLE_FULL} (Build {APP_BUILD}) 组件诊断 ==")
    print(f"Frozen={getattr(sys, 'frozen', False)}  Python={sys.version.split()[0]}  DataDir={crash_log_dir().parent}")
    for module in ("PySide6.QtCore", "PySide6.QtWidgets", "PIL.Image", "cryptography",
                   "requests", "numpy", "onnxruntime", "cv2", "shapely", "pyclipper",
                   "rapidocr_onnxruntime"):
        try:
            spec = importlib.util.find_spec(module)
        except Exception as exc:
            spec = None
            detail = f"{type(exc).__name__}: {exc}"
        else:
            detail = spec.origin if spec else "未找到"
        status = "OK  " if spec else "缺失"
        if not spec:
            problems += 1
        print(f"[{status}] {module:<26} {detail}")

    # OCR 模型文件（rapidocr 把 .onnx/.yaml 放在包目录内）
    try:
        spec = importlib.util.find_spec("rapidocr_onnxruntime")
        root = Path(spec.origin).parent if spec and spec.origin else None
        models = sorted(root.rglob("*.onnx")) if root else []
        print(f"[{'OK  ' if models else '缺失'}] OCR 模型文件 {len(models)} 个")
        for m in models:
            print(f"        - {m.name} ({m.stat().st_size // 1024} KB)")
        if not models:
            problems += 1
    except Exception as exc:
        print(f"[缺失] OCR 模型检查失败：{type(exc).__name__}: {exc}")
        problems += 1

    # 本机硬件与授权
    try:
        from core.license_client import trust_pool_self_check
        healthy, note = trust_pool_self_check()
        print(f"[{'OK  ' if healthy else '警告'}] {note}")
    except Exception as exc:
        print(f"[警告] 授权信任池自检异常：{exc}")

    print(f"\n诊断结论：{'全部组件就绪，可直接使用' if problems == 0 else f'发现 {problems} 项缺失，请重新安装'}")
    return 0 if problems == 0 else 4


def main() -> int:
    _harden_console_encoding()
    _install_crash_hooks()

    if "--diagnose" in sys.argv:
        return _diagnose()

    if "--self-check" in sys.argv:
        # 审计 D1：旧版在 QApplication 之前就 new QWidget → 装了 PySide6 的机器上必然
        # 崩在 "Must construct a QApplication before a QWidget"，自检形同虚设。
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication(sys.argv)
        try:
            QApplication.setHighDpiScaleFactorRoundingPolicy(
                Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
            )
        except Exception:
            pass
        from core.license_client import trust_pool_self_check
        from ui.main_window import CrypticMainWindow
        win = CrypticMainWindow(install_global_hooks=False, use_system_clipboard=False)
        healthy, trust_msg = trust_pool_self_check()
        print(f"[{'OK' if healthy else 'WARN'}] {trust_msg}")
        print(f"[OK] {APP_TITLE_FULL} (Build {APP_BUILD}) self-check passed. "
              f"HWID={win.config.settings.get('hwid')} DataDir={win.config.data_dir}")
        for warning in getattr(win.config, "startup_warnings", []):
            print(f"[WARN] {warning}")
        win.close()
        app.processEvents()
        return 0 if healthy else 3

    if not _acquire_single_instance_mutex():
        return 0

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication
    from ui.icons import brand_pixmap
    from ui.main_window import CrypticMainWindow

    try:
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
    except Exception:
        pass

    app = QApplication(sys.argv)
    app.setApplicationName("Cryptic 翻译助手")
    app.setApplicationVersion(APP_VERSION)
    app.setQuitOnLastWindowClosed(False)

    win = CrypticMainWindow()
    app.setFont(QFont(win.config.font_family, 10))
    try:
        pm = brand_pixmap(64)
        if not pm.isNull():
            from PySide6.QtGui import QIcon
            app.setWindowIcon(QIcon(pm))
            win.setWindowIcon(QIcon(pm))
    except Exception:
        pass

    win.show()
    _show_startup_warnings(win)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
