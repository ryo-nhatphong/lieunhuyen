"""Cancellable, source-preserving concatenation of heterogeneous video clips."""
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import time
from typing import Any, Dict, Optional
from backend.config import FFMPEG_EXE


def _run(args, cancelled, check=True):
    if cancelled():
        raise InterruptedError('Đã dừng gộp video.')
    with tempfile.TemporaryFile() as log:
        popen_kw = {"stdout": subprocess.DEVNULL, "stderr": log}
        if os.name == 'nt':
            popen_kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        process = subprocess.Popen([FFMPEG_EXE, '-nostdin', '-y', '-hide_banner', *args], **popen_kw)
        try:
            while process.poll() is None:
                if cancelled():
                    raise InterruptedError('Đã dừng gộp video.')
                time.sleep(.2)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        log.seek(0)
        text = log.read().decode('utf-8', errors='replace')
    if check and process.returncode:
        raise RuntimeError('Không thể gộp video: ' + text[-1500:])
    return text



def duration_seconds(probe):
    match = re.search(r'Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)', probe)
    if not match:
        raise ValueError('Không đọc được thời lượng video.')
    hours, minutes, seconds = map(float, match.groups())
    return hours * 3600 + minutes * 60 + seconds


def presentation_lengths(path):
    """Read movie-clock track durations from MP4 headers without scanning media packets."""
    def boxes(file, start, end):
        while start + 8 <= end:
            file.seek(start)
            size, kind = struct.unpack('>I4s', file.read(8))
            header = 8
            if size == 1:
                size, = struct.unpack('>Q', file.read(8))
                header = 16
            elif size == 0:
                size = end - start
            if size < header or start + size > end:
                raise ValueError('MP4 có header không hợp lệ')
            yield kind, start + header, start + size
            start += size

    def clock(file, begin, end, timescale):
        file.seek(begin)
        data = file.read(min(end - begin, 40))
        if not data or data[0] not in (0, 1):
            raise ValueError('Không đọc được đồng hồ MP4')
        offset = (20 if data[0] else 12) + (0 if timescale else 8)
        return struct.unpack_from('>I' if timescale or not data[0] else '>Q', data, offset)[0]

    with path.open('rb') as file:
        for kind, start, end in boxes(file, 0, path.stat().st_size):
            if kind != b'moov':
                continue
            durations = []
            scale = 0
            for kind, begin, limit in boxes(file, start, end):
                if kind == b'mvhd':
                    scale = clock(file, begin, limit, True)
                if kind == b'trak':
                    for child, pos, stop in boxes(file, begin, limit):
                        if child == b'tkhd':
                            durations.append(clock(file, pos, stop, False))
            if scale and len(durations) == 2 and min(durations) > 0:
                return [n / scale for n in durations]
    raise ValueError('Không có thời lượng của cả hai luồng')


def verify_merged_video(path, cancelled):
    """Check mandatory tracks and decode a short opening window, including on resume."""
    from backend import cancellation

    message = "Không xác minh được video gộp; các tập nguồn được giữ nguyên. Hãy tạo tác vụ gộp mới."
    try:
        presentation_lengths(path)
        result = cancellation.run(
            [FFMPEG_EXE, "-nostdin", "-v", "error", "-xerror", "-i", str(path),
             "-map", "0:v:0", "-map", "0:a:0", "-t", "0.25", "-progress", "pipe:1", "-f", "null", "-"],
            cancel_check=cancelled, capture_output=True, text=True, timeout=25,
        )
    except cancellation.TaskCancelled:
        raise
    except (OSError, ValueError, struct.error, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(message) from exc
    if result.returncode or not any(int(n) > 0 for n in re.findall(r"^frame=(\d+)$", result.stdout, re.M)):
        raise RuntimeError(message)


def _probe_start_seconds(probe):
    match = re.search(r'start:\s*(-?\d+(?:\.\d+)?)', probe)
    return float(match.group(1)) if match else 0.0


def _probe_fps(probe):
    match = re.search(r'(\d+(?:\.\d+)?)\s*fps\b', probe)
    if match:
        val = float(match.group(1))
        if 15.0 <= val <= 60.0:
            return f'{val:.3f}'.rstrip('0').rstrip('.')
    return '30'


def _nvenc_available():
    try:
        from backend.render_service import has_nvenc
        return bool(has_nvenc())
    except Exception:
        return False


def _best_hw_encoder():
    try:
        from backend.render_service import detect_best_encoder
        enc = detect_best_encoder()
        return enc if enc != 'libx264' else None
    except Exception:
        return None


def compute_episode_markers(paths, cancelled=None):
    """Compute chapter/episode boundary markers [{index, title, start_ms, end_ms}] for merged clips."""
    cancel_fn = cancelled or (lambda: False)
    markers = []
    cursor_ms = 0
    for idx, p in enumerate(paths, 1):
        path = Path(p)
        probe = _run(['-i', str(path)], cancel_fn, check=False)
        try:
            dur_ms = max(0, int(round(duration_seconds(probe) * 1000)))
        except ValueError:
            dur_ms = 0
        markers.append({
            'index': idx,
            'title': path.stem,
            'start_ms': cursor_ms,
            'end_ms': cursor_ms + dur_ms,
        })
        cursor_ms += dur_ms
    return markers


def _probe_stream_profile(probe: str) -> Optional[Dict[str, Any]]:
    """Extract normalized video/audio stream profile from FFmpeg probe stderr."""
    v_line = next((line for line in probe.splitlines() if 'Video:' in line), '')
    a_line = next((line for line in probe.splitlines() if 'Audio:' in line), '')
    if not v_line or not a_line:
        return None
    v_codec_m = re.search(r'Video:\s*([a-zA-Z0-9_]+)', v_line)
    dims_m = re.search(r'\b(\d{2,5})x(\d{2,5})\b', v_line)
    a_codec_m = re.search(r'Audio:\s*([a-zA-Z0-9_]+)', a_line)
    sr_m = re.search(r'\b(\d{4,6})\s*Hz\b', a_line)
    if not (v_codec_m and dims_m and a_codec_m and sr_m):
        return None
    fps_val = float(_probe_fps(probe))
    ch = 1 if re.search(r'\bmono\b', a_line, re.I) else 2
    return {
        "v_codec": v_codec_m.group(1).lower(),
        "width": int(dims_m.group(1)),
        "height": int(dims_m.group(2)),
        "fps": fps_val,
        "a_codec": a_codec_m.group(1).lower(),
        "sample_rate": int(sr_m.group(1)),
        "channels": ch,
        "has_rotation": 'displaymatrix' in probe.lower(),
    }


def _profiles_stream_compatible(a: Dict[str, Any], b: Dict[str, Any], fps_tol: float = 1.0) -> bool:
    """Return True if two clips can be stream-copy concatenated (allowing |Δfps| <= fps_tol)."""
    if a["has_rotation"] or b["has_rotation"]:
        return False
    return (
        a["v_codec"] == b["v_codec"]
        and a["width"] == b["width"]
        and a["height"] == b["height"]
        and a["a_codec"] == b["a_codec"]
        and a["sample_rate"] == b["sample_rate"]
        and a["channels"] == b["channels"]
        and abs(a["fps"] - b["fps"]) <= fps_tol
    )


def _concat_via_mpegts(paths, folder, cancelled, progress):
    """Lossless H.264+AAC stream-copy concat via MPEG-TS (handles slight VFR/CFR & timebase diffs)."""
    ts_files = []
    for idx, p in enumerate(paths):
        progress(f'Đang nối nhanh (stream-copy) tập {idx + 1}/{len(paths)}…')
        ts_path = folder / f'part_{idx:04d}.ts'
        _run(
            [
                '-i', str(p),
                '-map', '0:v:0', '-map', '0:a:0',
                '-c', 'copy',
                '-bsf:v', 'h264_mp4toannexb',
                '-f', 'mpegts',
                str(ts_path),
            ],
            cancelled,
        )
        ts_files.append(ts_path)
    out_mp4 = folder / 'ts_merged.mp4'
    concat_spec = 'concat:' + '|'.join(str(p) for p in ts_files)
    progress('Đang đóng gói MP4 (+faststart)…')
    _run(
        [
            '-i', concat_spec,
            '-c', 'copy',
            '-bsf:a', 'aac_adtstoasc',
            '-movflags', '+faststart',
            str(out_mp4),
        ],
        cancelled,
    )
    for ts_path in ts_files:
        ts_path.unlink(missing_ok=True)
    if not out_mp4.is_file() or out_mp4.stat().st_size == 0:
        return None
    return out_mp4


def try_stream_copy(paths, probes, folder, cancelled, progress):
    """Use bundled FFmpeg even on standalone Windows installations without ffprobe."""
    profiles = [_probe_stream_profile(pr) for pr in probes]
    if any(p is None for p in profiles):
        return None
    ref_prof = profiles[0]
    if ref_prof["v_codec"] not in ("h264", "hevc") or ref_prof["a_codec"] != "aac":
        return None
    if not all(_profiles_stream_compatible(ref_prof, p, fps_tol=1.0) for p in profiles[1:]):
        return None

    # First check if strict MP4 concat demuxer is possible (fastest, zero intermediate TS)
    exact_match = True
    reference = None
    durations = []
    for path, probe in zip(paths, probes):
        streams = [line.split(': ', 1)[-1] for line in probe.splitlines() if 'Stream #0:' in line]
        if len(streams) != 2 or path.suffix.lower() != '.mp4' or abs(_probe_start_seconds(probe)) > 0.12:
            exact_match = False
            break
        header = folder / 'header.txt'
        _run(['-i', str(path), '-map', '0', '-c', 'copy', '-frames:v', '0', '-frames:a', '0',
              '-f', 'framehash', str(header)], cancelled)
        signature = (header.read_bytes(), tuple(re.sub(r', [\d.]+ kb/s', '', s) for s in streams))
        if reference is not None and signature != reference:
            exact_match = False
            break
        reference = signature
        try:
            lengths = presentation_lengths(path)
        except ValueError:
            exact_match = False
            break
        if any(abs(n - duration_seconds(probe)) > .25 for n in lengths):
            exact_match = False
            break
        durations.append(max(lengths))

    if exact_match:
        progress('Đang nối nhanh các tập tương thích…')
        listing = folder / 'sources.txt'
        def quote(path):
            value = path.as_posix()
            if '\n' in value or '\r' in value:
                raise ValueError('Đường dẫn nhiều dòng')
            return "'" + value.replace("'", "'\\''") + "'"
        listing.write_text(''.join('file ' + quote(p) + '\n' for p in paths), encoding='utf-8')
        output = folder / 'copy.mp4'
        log = _run(['-f', 'concat', '-safe', '0', '-protocol_whitelist', 'file', '-i', str(listing),
                    '-c', 'copy', '-movflags', '+faststart', str(output)], cancelled)
        ok = True
        for previous, current in re.findall(r'previous: ([-\d]+), current: ([-\d]+)', log):
            if int(previous) - int(current) > 1024:
                ok = False
                break
        if ok and 'corrupt' not in log.lower() and 'out of order' not in log.lower():
            for stream in ('0:v:0', '0:a:0'):
                report = folder / 'progress.txt'
                _run(['-i', str(output), '-map', stream, '-c', 'copy', '-progress', str(report),
                      '-f', 'null', '-'], cancelled)
                times = re.findall(r'^out_time_us=(\d+)$', report.read_text(), re.M)
                if not times or abs(int(times[-1]) / 1e6 - sum(durations)) > .25 + .005 * len(paths):
                    ok = False
                    break
            if ok:
                return output

    # Fallback: same resolution/sample_rate/codec with |Δfps| <= 1.0 -> lossless MPEG-TS concat
    if ref_prof["v_codec"] == "h264":
        return _concat_via_mpegts(paths, folder, cancelled, progress)
    return None


def merge_videos(paths, output, cancelled, progress):
    paths = [Path(p).resolve() for p in paths]
    output = Path(output).resolve()
    if not 2 <= len(paths) <= 200:
        raise ValueError('Chọn từ 2 đến 200 video để gộp.')
    if output in paths or output.exists():
        raise FileExistsError('File kết quả đã tồn tại; không ghi đè video nguồn.')
    if any(not p.is_file() or p.stat().st_size == 0 for p in paths):
        raise ValueError('Video nguồn không tồn tại hoặc đang trống.')
    output.parent.mkdir(parents=True, exist_ok=True)
    probes = [_run(['-i', str(p)], cancelled, check=False) for p in paths]
    video_line = next((line for line in probes[0].splitlines() if 'Video:' in line), '')
    dims = re.search(r'\b(\d{2,5})x(\d{2,5})\b', video_line)
    if not dims:
        raise ValueError('Không đọc được khung hình video đầu tiên.')
    width, height = (int(v) // 2 * 2 for v in dims.groups())
    rot_m = re.search(r'rotation of\s+(-?\d+(?:\.\d+)?)\s+degrees', probes[0], re.IGNORECASE)
    if rot_m:
        try:
            angle = abs(round(float(rot_m.group(1)))) % 360
            if angle in (90, 270):
                width, height = height, width
        except ValueError:
            pass
    if not (2 <= width <= 7680 and 2 <= height <= 7680):
        raise ValueError('Kích thước video không được hỗ trợ.')
    with tempfile.TemporaryDirectory(prefix='merge-', dir=output.parent) as tmp:
        folder = Path(tmp)
        try:
            copied = try_stream_copy(paths, probes, folder, cancelled, progress)
        except (RuntimeError, ValueError, struct.error):
            copied = None
        if copied:
            if cancelled():
                raise InterruptedError('Đã dừng gộp video.')
            os.replace(copied, output)
            return
        target_fps = _probe_fps(probes[0])
        hw_encoder = _best_hw_encoder()
        gop = max(24, int(round(float(target_fps) * 2)))

        # Selective re-encode: if the reference clip is H.264+AAC and at least one clip matches it,
        # only re-encode mismatched clips (e.g., a single 720p outro clip) and stream-copy the rest via MPEG-TS.
        profiles = [_probe_stream_profile(pr) for pr in probes]
        ref_prof = profiles[0]
        if (
            ref_prof is not None
            and ref_prof["v_codec"] == "h264"
            and ref_prof["a_codec"] == "aac"
            and not ref_prof["has_rotation"]
        ):
            mismatched = [
                i for i, pr in enumerate(profiles)
                if pr is None or not _profiles_stream_compatible(ref_prof, pr, fps_tol=1.0)
            ]
            if 0 < len(mismatched) < len(paths):
                try:
                    prepared_paths = list(paths)
                    target_sr = str(ref_prof["sample_rate"])
                    target_ch = str(ref_prof["channels"])
                    for idx in mismatched:
                        source = paths[idx]
                        probe = probes[idx]
                        progress(f'Đang chuẩn hóa chọn lọc tập lệch thông số {idx + 1}/{len(paths)}…')
                        norm_path = folder / f'norm_{idx:04d}.mp4'
                        audio = 'Audio:' in probe
                        length = duration_seconds(probe)
                        if length <= 0:
                            raise ValueError('Video có thời lượng không hợp lệ.')
                        args = ['-i', str(source)]
                        if not audio:
                            args += ['-f', 'lavfi', '-i', f'anullsrc=r={target_sr}:cl=stereo']
                        args += [
                            '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20',
                            '-g', str(gop), '-pix_fmt', 'yuv420p', '-threads', '0',
                            '-map', '0:v:0', '-map', '0:a:0' if audio else '1:a:0',
                            '-vf', f'scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1',
                            '-r', target_fps,
                            '-c:a', 'aac', '-ar', target_sr, '-ac', target_ch, '-b:a', '192k',
                            '-af', 'apad', '-t', str(length),
                            str(norm_path),
                        ]
                        _run(args, cancelled)
                        prepared_paths[idx] = norm_path
                    ts_merged = _concat_via_mpegts(prepared_paths, folder, cancelled, progress)
                    if ts_merged:
                        if cancelled():
                            raise InterruptedError('Đã dừng gộp video.')
                        os.replace(ts_merged, output)
                        return
                except (RuntimeError, ValueError):
                    pass

        def _encode_all(use_hw_encoder):
            encoded_names = []
            for index, (source, probe) in enumerate(zip(paths, probes)):
                progress(f'Đang chuẩn hóa video {index + 1}/{len(paths)}…')
                name = f'clip_{index:04d}.mp4'
                encoded_names.append(name)
                args = ['-i', str(source)]
                audio = 'Audio:' in probe
                duration = re.search(r'Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)', probe)
                if not duration:
                    raise ValueError('Không đọc được thời lượng video: ' + source.name)
                hours, minutes, seconds = map(float, duration.groups())
                length = hours * 3600 + minutes * 60 + seconds
                if length <= 0:
                    raise ValueError('Video có thời lượng không hợp lệ.')
                if not audio:
                    args += ['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo']
                common_tail = [
                    '-map', '0:v:0', '-map', '0:a:0' if audio else '1:a:0',
                    '-vf', f'scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1',
                    '-r', target_fps,
                    '-c:a', 'aac', '-ar', '48000', '-ac', '2', '-b:a', '192k',
                    '-af', 'apad', '-t', str(length), str(folder / name),
                ]
                if use_hw_encoder:
                    from backend.render_service import build_video_encoder_args
                    gpu_enc, _ = build_video_encoder_args(use_hw_encoder, gop=gop, cq_mode=True)
                    _run(args + gpu_enc + common_tail, cancelled)
                else:
                    cpu_enc = ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-g', str(gop), '-pix_fmt', 'yuv420p', '-threads', '0']
                    _run(args + cpu_enc + common_tail, cancelled)
            return encoded_names

        if hw_encoder:
            try:
                names = _encode_all(hw_encoder)
            except RuntimeError:
                names = _encode_all(None)
        else:
            names = _encode_all(None)
        listing = folder / 'concat.txt'
        listing.write_text(''.join(f"file '{name}'\n" for name in names), encoding='utf-8')
        progress('Đang hoàn tất file video gộp…')
        result = folder / 'merged.mp4'
        _run(['-f', 'concat', '-safe', '1', '-i', str(listing), '-c', 'copy', '-movflags', '+faststart', str(result)], cancelled)
        if not result.is_file() or not result.stat().st_size:
            raise RuntimeError('File video gộp đang trống.')
        if cancelled():
            raise InterruptedError('Đã dừng gộp video.')
        os.replace(result, output)
