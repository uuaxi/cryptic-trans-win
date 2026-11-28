#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""原子组件层（Atomic Design）。

《软件通用要求 · 原子化组件解耦》：
    任何高频出现的元素（按钮、输入框、弹窗）必须抽离成独立母版，
    改一处则全局联动，严禁在不同页面写死重复样式。

本包只提供原子/分子级积木，不含业务逻辑：
    touch          — TouchTarget：把任意控件包成 >=44x44 触控热区
    confirm_dialog — ConfirmDialog：破坏性操作二次确认（警示红 + Esc + 遮罩关闭）
    skeleton       — SkeletonCard / SkeletonWall：流光骨架屏
    empty_state    — EmptyState：智能缺省页（线性插画 + 原因 + CTA）
    toast          — ToastManager / NetworkMonitor：顶部胶囊非阻断提示
    form_field     — ValidatedLineEdit：失焦即验 + 摇头 + 号码自动分段
"""
from .touch import TouchTarget, wrap_touch
from .confirm_dialog import ConfirmDialog, confirm, alert
from .skeleton import SkeletonCard, SkeletonWall, SkeletonBlock
from .empty_state import EmptyState, EmptyKind
from .toast import ToastManager, Toast, NetworkMonitor
from .form_field import ValidatedLineEdit, FieldSpec, Formatters

__all__ = [
    "TouchTarget",
    "wrap_touch",
    "ConfirmDialog",
    "confirm",
    "alert",
    "SkeletonCard",
    "SkeletonWall",
    "SkeletonBlock",
    "EmptyState",
    "EmptyKind",
    "ToastManager",
    "Toast",
    "NetworkMonitor",
    "ValidatedLineEdit",
    "FieldSpec",
    "Formatters",
]