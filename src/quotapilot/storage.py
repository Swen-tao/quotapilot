"""同一数据目录的线程和进程互斥，状态文件原子替换，档案只追加。"""

import json
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

if os.name == "nt":
    import msvcrt
else:
    import fcntl

_mutexes = {}
_guard = threading.Lock()


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


@contextmanager
def locked(directory, name="state"):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = (directory / (name + ".lock")).resolve()
    with _guard:
        mutex = _mutexes.setdefault(path, threading.Lock())
    with mutex, path.open("a+b") as handle:
        if os.name == "nt":
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def read_json(path, default=None):
    try:
        with path.open(encoding="utf-8-sig") as handle:
            return json.load(handle)
    except FileNotFoundError:
        if default is None:
            raise
        return default


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        with tmp.open("x", encoding="utf-8") as handle:
            handle.write(encode(obj) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(6):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.02 * (attempt + 1))
    finally:
        tmp.unlink(missing_ok=True)


def append(path, event, *, separate_tail=False):
    line = (encode(event) + "\n").encode()
    with path.open("a+b" if separate_tail else "ab") as handle:
        # 只有可跳过坏行的快照允许隔开残尾。占额日志仍须完整重放后才能追加。
        if separate_tail and handle.seek(0, os.SEEK_END):
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) != b"\n":
                line = b"\n" + line
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())


def records(path):
    if path.exists():
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                if not line.endswith("\n"):
                    raise ValueError("incomplete journal")
                yield json.loads(line)
