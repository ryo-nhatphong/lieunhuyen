"""
HardsubOCREngine — Quét phụ đề cứng (Hardsub) từ khung hình video ra phụ đề .srt
Sử dụng RapidOCR ONNX, Keyframe Diffing (MSE / Histogram Delta) và thuật toán gộp trùng lặp.
"""

from __future__ import annotations

import difflib
import logging
import math
import os
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import cv2
import numpy as np

try:
    from rapidocr_onnxruntime import RapidOCR
    _OCR_AVAILABLE = True
except ImportError:
    RapidOCR = None
    _OCR_AVAILABLE = False


def _ms_to_srt_time(ms: int) -> str:
    s, ms_rem = divmod(max(0, ms), 1000)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d},{ms_rem:03d}"


class HardsubOCREngine:
    def __init__(self):
        self._ocr = None
        self._provider = "CPUExecutionProvider"

    def _get_ocr(self) -> Any:
        if not _OCR_AVAILABLE:
            raise RuntimeError("rapidocr_onnxruntime chưa được cài đặt.")
        if self._ocr is None:
            # Tự động chọn provider tối ưu nếu khả dụng
            import onnxruntime as ort
            available = ort.get_available_providers()
            if "CUDAExecutionProvider" in available:
                self._provider = "CUDAExecutionProvider"
            elif "DmlExecutionProvider" in available:
                self._provider = "DmlExecutionProvider"
            else:
                self._provider = "CPUExecutionProvider"
            logging.info(f"[HardsubOCR] Khởi tạo RapidOCR trên provider: {self._provider}")
            self._ocr = RapidOCR()
        return self._ocr

    @property
    def provider_name(self) -> str:
        if not self._ocr:
            try:
                self._get_ocr()
            except Exception:
                return "Not Available"
        return self._provider

    def preview_roi_frame(
        self,
        video_path: str | Path,
        time_ms: int,
        roi: Tuple[float, float, float, float] = (0.05, 0.78, 0.90, 0.20),
    ) -> Optional[np.ndarray]:
        """Trích xuất 1 frame tại time_ms và crop vùng ROI."""
        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            return None
        try:
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0, time_ms))
            ret, frame = cap.read()
            if not ret or frame is None:
                return None
            h, w = frame.shape[:2]
            rx, ry, rw, rh = roi
            x1 = max(0, int(rx * w))
            y1 = max(0, int(ry * h))
            x2 = min(w, int((rx + rw) * w))
            y2 = min(h, int((ry + rh) * h))
            if x2 <= x1 or y2 <= y1:
                return frame
            return frame[y1:y2, x1:x2]
        finally:
            cap.release()

    def scan_video(
        self,
        video_path: str | Path,
        roi: Tuple[float, float, float, float] = (0.05, 0.78, 0.90, 0.20),
        fps_sample: float = 4.0,
        min_confidence: float = 0.65,
        similarity_threshold: float = 0.85,
        min_duration_ms: int = 300,
        start_ms: Optional[int] = None,
        end_ms: Optional[int] = None,
        progress_callback: Optional[Callable[[int, int, int], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Quét video theo vùng ROI, dùng Keyframe Diffing để lọc khung tĩnh,
        nhận diện qua RapidOCR và gộp các frame liên tiếp thành danh sách câu thoại (cues).
        """
        ocr = self._get_ocr()
        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            raise FileNotFoundError(f"Không thể mở file video: {video_path}")

        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        orig_fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        duration_ms = int((total_frames / orig_fps) * 1000)

        scan_start_ms = max(0, start_ms or 0)
        scan_end_ms = min(duration_ms, end_ms or duration_ms) if duration_ms > 0 else (end_ms or 0)
        if scan_end_ms <= scan_start_ms:
            scan_end_ms = duration_ms

        # Tính bước nhảy khung hình theo fps_sample (mặc định 4 FPS -> 250ms/mẫu)
        sample_step_ms = max(50, int(1000.0 / max(0.5, fps_sample)))
        curr_time_ms = scan_start_ms

        raw_detections: List[Dict[str, Any]] = []
        prev_roi_gray: Optional[np.ndarray] = None
        prev_text = ""
        prev_conf = 0.0

        diff_threshold = 8.5  # Ngưỡng biến thiên MSE tối thiểu giữa 2 frame để quét OCR

        total_span_ms = max(1, scan_end_ms - scan_start_ms)
        last_reported_pct = -1

        try:
            while curr_time_ms <= scan_end_ms:
                if cancel_check and cancel_check():
                    logging.info("[HardsubOCR] Nhận lệnh HỦY quét từ người dùng.")
                    break

                cap.set(cv2.CAP_PROP_POS_MSEC, curr_time_ms)
                ret, frame = cap.read()
                if not ret or frame is None:
                    break

                h, w = frame.shape[:2]
                rx, ry, rw, rh = roi
                x1 = max(0, int(rx * w))
                y1 = max(0, int(ry * h))
                x2 = min(w, int((rx + rw) * w))
                y2 = min(h, int((ry + rh) * h))

                if x2 <= x1 or y2 <= y1:
                    roi_crop = frame
                else:
                    roi_crop = frame[y1:y2, x1:x2]

                roi_gray = cv2.cvtColor(roi_crop, cv2.COLOR_BGR2GRAY)

                # Keyframe Diffing: Nếu frame hiện tại giống hệt frame trước, tái sử dụng kết quả text
                should_run_ocr = True
                if prev_roi_gray is not None and prev_roi_gray.shape == roi_gray.shape:
                    mse = float(np.mean((roi_gray.astype("float") - prev_roi_gray.astype("float")) ** 2))
                    if mse < diff_threshold:
                        should_run_ocr = False

                if should_run_ocr:
                    # Chạy OCR trên vùng ROI
                    ocr_results, _ = ocr(roi_crop)
                    lines_found = []
                    if ocr_results:
                        for box, text, conf in ocr_results:
                            if conf >= min_confidence:
                                clean_t = text.strip()
                                if clean_t:
                                    y_pos = box[0][1] if box and len(box) > 0 else 0
                                    lines_found.append((y_pos, clean_t, float(conf)))

                    if lines_found:
                        # Sắp xếp các dòng từ trên xuống dưới nếu có phụ đề 2 dòng
                        lines_found.sort(key=lambda item: item[0])
                        combined_text = " ".join(item[1] for item in lines_found)
                        avg_conf = sum(item[2] for item in lines_found) / len(lines_found)

                        raw_detections.append({
                            "time_ms": curr_time_ms,
                            "text": combined_text,
                            "conf": avg_conf,
                        })
                        prev_text = combined_text
                        prev_conf = avg_conf
                    else:
                        prev_text = ""
                        prev_conf = 0.0

                    prev_roi_gray = roi_gray
                else:
                    # Khung hình chữ đứng yên
                    if prev_text:
                        raw_detections.append({
                            "time_ms": curr_time_ms,
                            "text": prev_text,
                            "conf": prev_conf,
                        })

                # Báo cáo tiến độ
                pct = int(((curr_time_ms - scan_start_ms) / total_span_ms) * 100)
                if pct != last_reported_pct and progress_callback:
                    last_reported_pct = pct
                    progress_callback(pct, curr_time_ms, len(raw_detections))

                curr_time_ms += sample_step_ms

        finally:
            cap.release()

        # Gộp các frame liên tiếp thành các câu thoại hoàn chỉnh (Clustering / Merging)
        cues = self._cluster_detections(
            raw_detections,
            sample_step_ms=sample_step_ms,
            similarity_thresh=similarity_threshold,
            min_duration_ms=min_duration_ms,
        )

        if progress_callback:
            progress_callback(100, scan_end_ms, len(cues))

        return cues

    def _cluster_detections(
        self,
        detections: List[Dict[str, Any]],
        sample_step_ms: int,
        similarity_thresh: float = 0.85,
        min_duration_ms: int = 300,
    ) -> List[Dict[str, Any]]:
        if not detections:
            return []

        clusters: List[List[Dict[str, Any]]] = []
        curr_cluster: List[Dict[str, Any]] = [detections[0]]

        for i in range(1, len(detections)):
            prev = curr_cluster[-1]
            curr = detections[i]

            time_gap = curr["time_ms"] - prev["time_ms"]
            sim = difflib.SequenceMatcher(None, prev["text"], curr["text"]).ratio()

            # Nếu thời gian liền kề và nội dung văn bản tương đồng cao -> gộp vào cùng câu
            if time_gap <= (sample_step_ms * 2.2) and sim >= similarity_thresh:
                curr_cluster.append(curr)
            else:
                clusters.append(curr_cluster)
                curr_cluster = [curr]

        if curr_cluster:
            clusters.append(curr_cluster)

        cues: List[Dict[str, Any]] = []
        idx = 1
        for cl in clusters:
            start_ms = cl[0]["time_ms"]
            # Mở rộng thời gian kết thúc của câu bằng 1 bước lấy mẫu
            end_ms = cl[-1]["time_ms"] + sample_step_ms

            # Chọn văn bản có điểm tin cậy (confidence) cao nhất trong cụm
            best_det = max(cl, key=lambda d: d.get("conf", 0.0))
            text = best_det["text"].strip()

            # Lọc bỏ nhiễu quá ngắn
            if (end_ms - start_ms) >= min_duration_ms and len(text) > 0:
                cues.append({
                    "id": f"cue-{idx:04d}",
                    "index": idx,
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                    "source_text": text,
                    "translated_text": "",
                    "speaker": "Người dẫn chuyện",
                    "voice_type": "BV074_streaming",
                    "tts_file": None,
                    "tts_audio_url": None,
                    "tts_duration_ms": 0,
                    "tts_speed": 1.0,
                    "volume": 1.0,
                    "ocr_confidence": round(best_det.get("conf", 0.0), 3),
                })
                idx += 1

        return cues

    def export_cues_to_srt(self, cues: List[Dict[str, Any]], output_path: str | Path) -> Path:
        """Xuất danh sách cues quét được ra file phụ đề .srt chuẩn UTF-8."""
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        lines = []
        for i, c in enumerate(cues, 1):
            start_t = _ms_to_srt_time(c.get("start_ms", 0))
            end_t = _ms_to_srt_time(c.get("end_ms", 0))
            text = c.get("source_text") or c.get("translated_text") or ""
            lines.append(str(i))
            lines.append(f"{start_t} --> {end_t}")
            lines.append(text)
            lines.append("")
        out.write_text("\n".join(lines), encoding="utf-8")
        return out


# Singleton instance
ocr_engine = HardsubOCREngine()
