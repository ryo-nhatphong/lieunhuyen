"""Cancellable, source-preserving concatenation of heterogeneous video clips."""
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import time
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


def try_stream_copy(paths, probes, folder, cancelled, progress):
    """Use bundled FFmpeg even on standalone Windows installations without ffprobe."""
    reference = None
    durations = []
    for path, probe in zip(paths, probes):
        streams = [line.split(': ', 1)[-1] for line in probe.splitlines() if 'Stream #0:' in line]
        is_supported_v = len(streams) == 2 and (
            streams[0].startswith('Video: h264') or streams[0].startswith('Video: hevc')
        )
        if not is_supported_v or not streams[1].startswith('Audio: aac') or 'displaymatrix' in probe:
            return None
        if path.suffix.lower() != '.mp4' or abs(_probe_start_seconds(probe)) > 0.12:
            return None
        # Hash codec initialization data as well as comparing geometry, fps and stream time bases.
        header = folder / 'header.txt'
        _run(['-i', str(path), '-map', '0', '-c', 'copy', '-frames:v', '0', '-frames:a', '0',
              '-f', 'framehash', str(header)], cancelled)
        signature = (header.read_bytes(), tuple(re.sub(r', [\d.]+ kb/s', '', s) for s in streams))
        if reference is not None and signature != reference:
            return None
        reference = signature
        lengths = presentation_lengths(path)
        if any(abs(n - duration_seconds(probe)) > .25 for n in lengths):
            return None
        durations.append(max(lengths))
    progress('Đang nối nhanh các tập tương thích…')
    listing = folder / 'sources.txt'
    # Paths in the generated list are restricted to local input; quote FFmpeg syntax.
    def quote(path):
        value = path.as_posix()
        if '\n' in value or '\r' in value:
            raise ValueError('Đường dẫn nhiều dòng')
        return "'" + value.replace("'", "'\\''") + "'"
    listing.write_text(''.join('file ' + quote(p) + '\n' for p in paths), encoding='utf-8')
    output = folder / 'copy.mp4'
    log = _run(['-f', 'concat', '-safe', '0', '-protocol_whitelist', 'file', '-i', str(listing),
                '-c', 'copy', '-movflags', '+faststart', str(output)], cancelled)
    for previous, current in re.findall(r'previous: ([-\d]+), current: ([-\d]+)', log):
        if int(previous) - int(current) > 1024:
            return None
    if 'corrupt' in log.lower() or 'out of order' in log.lower():
        return None
    # Scan each stream without decoding. Reject a truncated track even if the container duration looks right.
    for stream in ('0:v:0', '0:a:0'):
        report = folder / 'progress.txt'
        _run(['-i', str(output), '-map', stream, '-c', 'copy', '-progress', str(report),
              '-f', 'null', '-'], cancelled)
        times = re.findall(r'^out_time_us=(\d+)$', report.read_text(), re.M)
        if not times or abs(int(times[-1]) / 1e6 - sum(durations)) > .25 + .005 * len(paths):
            return None
    return output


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
                    cpu_enc = ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-g', str(gop), '-pix_fmt', 'yuv420p', '-threads', '0']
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
