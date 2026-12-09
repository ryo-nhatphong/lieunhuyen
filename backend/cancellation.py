"""Cooperative cancellation with bounded shutdown of owned process trees."""
import os
import subprocess
import threading
import time
from contextvars import ContextVar, copy_context

CHECK = ContextVar('job_cancel_check', default=None)


class TaskCancelled(InterruptedError):
    pass


def check_cancelled(check=None):
    check = check or CHECK.get()
    if check and check(): raise TaskCancelled('Đã hủy tác vụ theo yêu cầu.')


def terminate_tree(proc):
    if proc.poll() is not None: return
    if os.name == 'nt':
        try:
            subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
    else:
        proc.terminate()
    try: proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill();proc.wait(timeout=2)


def run(cmd, *, cancel_check=None, timeout=None, check=False, capture_output=False, input=None, **kwargs):
    cancel_check = cancel_check or CHECK.get()
    check_cancelled(cancel_check)
    if capture_output: kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if input is not None: kwargs['stdin'] = subprocess.PIPE
    if os.name == 'nt': kwargs.setdefault('creationflags', subprocess.CREATE_NO_WINDOW)
    proc = subprocess.Popen(cmd, **kwargs)
    start = time.monotonic()
    try:
        first = True
        while True:
            check_cancelled(cancel_check)
            if timeout is not None and time.monotonic() - start > timeout:
                raise subprocess.TimeoutExpired(cmd, timeout)
            try:
                out, err = proc.communicate(input=input if first else None, timeout=.15)
                break
            except subprocess.TimeoutExpired:
                first = False
        check_cancelled(cancel_check)
        result = subprocess.CompletedProcess(cmd, proc.returncode, out, err)
        if check: result.check_returncode()
        return result
    except BaseException:
        terminate_tree(proc)
        try:
            proc.wait(timeout=3)
        except Exception:
            pass
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except Exception:
                    pass
        raise


def watchdog(proc, cancel_check):
    """Works even when FFmpeg stdout has stopped producing progress lines."""
    stopped, cancelled = threading.Event(), threading.Event()
    def watch():
        while not stopped.wait(.1):
            if cancel_check and cancel_check():
                cancelled.set()
                terminate_tree(proc)
                return
            if proc.poll() is not None: return
    context=copy_context()
    thread=threading.Thread(target=lambda: context.run(watch),daemon=True);thread.start()
    return stopped, cancelled, thread


def copy_file(source, destination):
    """Atomic final export, cancellable even across disks."""
    from pathlib import Path
    import uuid
    destination=Path(destination)
    pending=destination.with_name(destination.name+'.'+uuid.uuid4().hex+'.partial')
    try:
        with open(source,'rb') as src, pending.open('wb') as dst:
            while True:
                check_cancelled()
                chunk=src.read(1024*1024)
                if not chunk: break
                dst.write(chunk)
        check_cancelled()
        os.replace(pending,destination)
    finally: pending.unlink(missing_ok=True)
