from __future__ import annotations
import os
import signal
import structlog

logger = structlog.get_logger()

PID_FILE = os.path.expanduser("~/.ai-pr/daemon.pid")


def is_running() -> bool:
    """检查 daemon 是否在运行"""
    if not os.path.exists(PID_FILE):
        return False
    try:
        with open(PID_FILE) as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)  # 检查进程是否存在
        return True
    except (OSError, ValueError):
        return False


def write_pid():
    """写入 PID 文件"""
    os.makedirs(os.path.dirname(PID_FILE), exist_ok=True)
    with open(PID_FILE, "w") as f:
        f.write(str(os.getpid()))


def remove_pid():
    """移除 PID 文件"""
    if os.path.exists(PID_FILE):
        os.remove(PID_FILE)


def stop_daemon() -> bool:
    """停止 daemon"""
    if not os.path.exists(PID_FILE):
        return False
    try:
        with open(PID_FILE) as f:
            pid = int(f.read().strip())
        os.kill(pid, signal.SIGTERM)
        remove_pid()
        return True
    except (OSError, ValueError):
        remove_pid()
        return False
