#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
RapidOCR (ONNX Runtime) 文字识别引擎封装
设计要点：
1. 懒加载：首次真正识别时才初始化模型（避免启动卡顿），线程安全。
2. 优雅降级：依赖未安装 / 模型初始化失败时 available=False 并给出原因，
   上层界面据此提示"OCR 引擎不可用"，绝不伪造识别结果。
3. 输出统一为 {text, box=(x0,y0,x1,y1), score} 的轴对齐框（像素坐标，相对传入图片）。
"""
import threading
from typing import Any, Dict, List, Optional, Tuple

MIN_OCR_SCORE = 0.45


def ocr_components_present() -> tuple[bool, str]:
    """只查文件、不 import（import 会加载 onnxruntime 模型，启动时不应付出这个代价）。

    返回 (是否齐全, 说明)。用于启动自检与设置页状态提示——比「点了截图才发现
    不能用」体验好得多。
    """
    import importlib.util
    from pathlib import Path

    missing: list[str] = []
    for module in ("rapidocr_onnxruntime", "onnxruntime", "cv2", "numpy", "shapely", "pyclipper"):
        try:
            spec = importlib.util.find_spec(module)
        except Exception:
            spec = None
        if spec is None:
            missing.append(module)
    if missing:
        return False, "OCR 组件缺失：" + "、".join(missing) + "（请重新安装程序）"
    try:
        spec = importlib.util.find_spec("rapidocr_onnxruntime")
        root = Path(spec.origin).parent if spec and spec.origin else None
        models = list(root.rglob("*.onnx")) if root else []
    except Exception:
        models = []
    if not models:
        return False, "OCR 模型文件缺失（安装目录中的 rapidocr 模型被删除，请重新安装）"
    return True, f"OCR 组件就绪（{len(models)} 个模型）"


class OcrEngine:
    """RapidOCR 封装：真实 PP-OCR 推理，零伪造结果"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ocr: Optional[Any] = None
        self._load_error: str = ""
        self._initialized: bool = False

    @property
    def available(self) -> bool:
        self._ensure_initialized()
        return self._ocr is not None

    @property
    def unavailable_reason(self) -> str:
        self._ensure_initialized()
        return self._load_error

    def _ensure_initialized(self) -> None:
        with self._lock:
            if self._initialized:
                return
            self._initialized = True
            try:
                from rapidocr_onnxruntime import RapidOCR  # type: ignore

                self._ocr = RapidOCR()
            except Exception as exc:  # 依赖缺失或模型初始化失败
                self._ocr = None
                self._load_error = f"RapidOCR 初始化失败: {type(exc).__name__}: {exc}"

    def recognize_pil(self, pil_image: Any) -> List[Dict[str, Any]]:
        """
        对 PIL Image 执行真实 OCR，返回轴对齐文本行列表：
        [{text: str, box: (x0,y0,x1,y1), score: float}, ...]

        重要：RapidOCR 的检测器在宽字距/大字号下会把同一行拆成多个互相重叠的小框，
        逐框翻译会得到“你好 / 如何 / 天气 / 今天?”这类碎片并互相叠印。这里先把同一
        视觉行的框合并，再对合并框做一次“只识别不检测”的重识别，拿到完整句子。
        """
        if pil_image is None:
            return []
        self._ensure_initialized()
        if self._ocr is None:
            return []
        import numpy as np

        arr = np.array(pil_image.convert("RGB"))
        with self._lock:
            raw_result, _elapsed = self._ocr(arr)
        lines: List[Dict[str, Any]] = []
        if not raw_result:
            return lines
        for item in raw_result:
            try:
                box_points, text, score = item
                xs = [int(round(float(p[0]))) for p in box_points]
                ys = [int(round(float(p[1]))) for p in box_points]
                clean_text = str(text).strip()
                if not clean_text:
                    continue
                if float(score) < MIN_OCR_SCORE:
                    continue
                lines.append(
                    {
                        "text": clean_text,
                        "box": (min(xs), min(ys), max(xs), max(ys)),
                        "score": float(score),
                    }
                )
            except Exception:
                continue
        return self._merge_line_fragments(lines, pil_image)

    def _merge_line_fragments(
        self, lines: List[Dict[str, Any]], pil_image: Any
    ) -> List[Dict[str, Any]]:
        """把同一视觉行上互相重叠/紧邻的检测框合并为一个逻辑行。"""
        if len(lines) <= 1:
            return lines
        rows: List[List[Dict[str, Any]]] = []
        for ln in sorted(lines, key=lambda l: (l["box"][1], l["box"][0])):
            y0, y1 = ln["box"][1], ln["box"][3]
            placed = False
            for row in rows:
                ry0 = min(x["box"][1] for x in row)
                ry1 = max(x["box"][3] for x in row)
                overlap = min(ry1, y1) - max(ry0, y0)
                h = max(1, min(ry1 - ry0, y1 - y0))
                if overlap / h >= 0.5:
                    row.append(ln)
                    placed = True
                    break
            if not placed:
                rows.append([ln])

        merged: List[Dict[str, Any]] = []
        for row in rows:
            row.sort(key=lambda l: l["box"][0])
            segment: List[Dict[str, Any]] = []
            for ln in row:
                if not segment:
                    segment = [ln]
                    continue
                prev = segment[-1]
                gap = ln["box"][0] - prev["box"][2]
                h = max(1, prev["box"][3] - prev["box"][1])
                if gap <= h * 0.9:
                    segment.append(ln)
                else:
                    merged.append(self._merge_segment(segment, pil_image))
                    segment = [ln]
            if segment:
                merged.append(self._merge_segment(segment, pil_image))
        return merged

    def _merge_segment(self, segment: List[Dict[str, Any]], pil_image: Any) -> Dict[str, Any]:
        if len(segment) == 1:
            return segment[0]
        x0 = min(x["box"][0] for x in segment)
        y0 = min(x["box"][1] for x in segment)
        x1 = max(x["box"][2] for x in segment)
        y1 = max(x["box"][3] for x in segment)
        joined = " ".join(str(x["text"]).strip() for x in segment)
        score = min(float(x.get("score", 0.0)) for x in segment)
        # 合并后立即用“只识别”模式重读整行：比把重叠碎片直接拼接更准确
        try:
            import numpy as np

            pad = 2
            W, H = pil_image.size
            crop = pil_image.convert("RGB").crop(
                (max(0, x0 - pad), max(0, y0 - pad), min(W, x1 + pad), min(H, y1 + pad))
            )
            engine = self._ocr
            if engine is not None:
                with self._lock:
                    result, _ = engine(np.array(crop), use_det=False, use_cls=False, use_rec=True)
                if result:
                    item = result[0]
                    text = str(item[1]).strip() if len(item) >= 3 else str(item[0]).strip()
                    rec_score = float(item[2]) if len(item) >= 3 else float(item[1])
                    if text and rec_score >= MIN_OCR_SCORE:
                        joined = text
                        score = rec_score
        except Exception:
            pass
        return {"text": joined, "box": (x0, y0, x1, y1), "score": score}

    @staticmethod
    def sort_lines_reading_order(lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """按从上到下、从左到右的阅读顺序排序文本行"""
        return sorted(lines, key=lambda ln: (ln["box"][1] // 18, ln["box"][0]))


_shared_engine: Optional[OcrEngine] = None
_shared_lock = threading.Lock()


def get_shared_ocr_engine() -> OcrEngine:
    """进程级共享 OCR 引擎（模型只加载一次）"""
    global _shared_engine
    with _shared_lock:
        if _shared_engine is None:
            _shared_engine = OcrEngine()
        return _shared_engine
