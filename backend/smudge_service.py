"""
AdaptiveSmudgeEngine — Xóa & Làm mờ phụ đề gốc tùy chọn khi Render
Hỗ trợ 2 chế độ chính:
1. Siêu tốc: FFmpeg Delogo nội suy 4 cạnh vào tâm.
2. Mịn tự nhiên: OpenCV INPAINT_TELEA kết hợp Auto Text-Mask và Edge Feathering.
3. Chế độ mờ: Gaussian / Box Blur.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np


class AdaptiveSmudgeEngine:
    def __init__(self):
        pass

    def clamp_roi(
        self,
        roi: Tuple[float, float, float, float],
        width: int,
        height: int,
    ) -> Tuple[int, int, int, int]:
        """
        Quy đổi tọa độ tỉ lệ [0.0, 1.0] sang pixel tuyệt đối
        kèm ràng buộc an toàn cho FFmpeg delogo (x>=2, y>=2, x+w <= width-2, y+h <= height-2).
        """
        rx, ry, rw, rh = roi
        x = max(2, int(rx * width))
        y = max(2, int(ry * height))
        w = max(4, int(rw * width))
        h = max(4, int(rh * height))

        if (x + w) > (width - 2):
            w = max(4, width - 2 - x)
        if (y + h) > (height - 2):
            h = max(4, height - 2 - y)

        return (x, y, w, h)

    def build_ffmpeg_filter(
        self,
        roi: Tuple[float, float, float, float],
        width: int,
        height: int,
        mode: str = "delogo",
        blur_radius: int = 15,
        feather: int = 4,
        time_intervals: Optional[List[Tuple[float, float]]] = None,
    ) -> str:
        """
        Tạo chuỗi FFmpeg filter cho vùng xóa/mờ với Time-Range Bypass tùy chọn.
        """
        x, y, w, h = self.clamp_roi(roi, width, height)

        # Xây dựng điều kiện thời gian enable='between(t, s1, e1)+between(t, s2, e2)'
        enable_clause = ""
        if time_intervals and len(time_intervals) > 0:
            between_parts = [
                f"between(t,{start_s:.3f},{end_s:.3f})"
                for start_s, end_s in time_intervals
                if end_s > start_s
            ]
            if between_parts:
                enable_expr = "+".join(between_parts)
                enable_clause = f":enable='{enable_expr}'"

        if mode == "delogo":
            return f"delogo=x={x}:y={y}:w={w}:h={h}:show=0{enable_clause}"
        elif mode in ("gaussian", "boxblur"):
            rad = max(1, min(40, blur_radius))
            # Dùng split + boxblur + overlay có giới hạn tọa độ
            return f"boxblur=luma_radius={rad}:luma_power=2:enable='between(x,{x},{x+w})*between(y,{y},{y+h}){enable_clause.replace(':', '*')}'"
        else:
            # Mặc định delogo siêu tốc
            return f"delogo=x={x}:y={y}:w={w}:h={h}:show=0{enable_clause}"

    def inpaint_frame(
        self,
        frame: np.ndarray,
        roi: Tuple[float, float, float, float],
        inpaint_radius: int = 4,
        edge_feather: int = 2,
    ) -> np.ndarray:
        """
        Thực hiện OpenCV INPAINT_TELEA trên đúng vùng ROI của 1 frame (Crop-Only Processing).
        """
        h, w = frame.shape[:2]
        x, y, rw, rh = self.clamp_roi(roi, w, h)

        roi_img = frame[y : y + rh, x : x + rw]
        if roi_img.size == 0:
            return frame

        # Tạo mask nhị phân nhận diện nét chữ nổi bật trong vùng ROI
        gray = cv2.cvtColor(roi_img, cv2.COLOR_BGR2GRAY)
        # Sử dụng Adaptive Threshold hoặc Otsu để tìm nét chữ
        _, mask = cv2.threshold(gray, 200, 255, cv2.THRESH_BINARY)

        # Mở rộng nhẹ mask (dilation) để phủ hết viền chữ
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
        mask = cv2.dilate(mask, kernel, iterations=1)

        # Xóa chữ bằng Inpainting
        rad = max(2, min(15, inpaint_radius))
        inpainted_roi = cv2.inpaint(roi_img, mask, rad, cv2.INPAINT_TELEA)

        # Gán lại vùng đã xử lý vào khung hình
        result = frame.copy()
        result[y : y + rh, x : x + rw] = inpainted_roi
        return result


# Singleton instance
smudge_engine = AdaptiveSmudgeEngine()
