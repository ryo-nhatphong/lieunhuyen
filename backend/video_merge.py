"""Cancellable, source-preserving concatenation of heterogeneous video clips."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from backend.config import FFMPEG_EXE


def _run(args, cancelled, check=True):
    if cancelled():
        raise InterruptedError('Đã dừng gộp video.')
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen([FFMPEG_EXE, '-nostdin', '-y', '-hide_banner', *args], stdout=subprocess.DEVNULL, stderr=log)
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
    if not (2 <= width <= 7680 and 2 <= height <= 7680):
        raise ValueError('Kích thước video không được hỗ trợ.')
    with tempfile.TemporaryDirectory(prefix='merge-', dir=output.parent) as tmp:
        folder = Path(tmp)
        names = []
        for index, (source, probe) in enumerate(zip(paths, probes)):
            progress(f'Đang chuẩn hóa video {index + 1}/{len(paths)}…')
            name = f'clip_{index:04d}.mp4'
            names.append(name)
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
            args += ['-map', '0:v:0', '-map', '0:a:0' if audio else '1:a:0',
                     '-vf', f'scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1',
                     '-r', '30', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18',
                     '-pix_fmt', 'yuv420p', '-threads', '2', '-c:a', 'aac', '-ar', '48000',
                     '-ac', '2', '-b:a', '192k', '-af', 'apad', '-t', str(length), str(folder / name)]
            _run(args, cancelled)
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
