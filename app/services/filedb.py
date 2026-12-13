"""极简 JSON 落盘存储：data/ 目录下的注册表持久化。

并发与健壮性保障：
- 进程内按规范化路径共享 RLock，不同 JsonStore 实例指向同一文件时强互斥；
- 跨进程写操作使用同目录协作文件锁（Windows ``msvcrt.locking`` / POSIX ``fcntl.flock``），
  防止 Web 服务与 CLI（如 ``audit_data.py`` / ``backup``）并发写入踩踏，并带线程重入计数防自锁；
- 写入使用同目录唯一临时文件 + fsync + Windows 退避重试 os.replace，避免固定 .tmp 踩踏；
- 仅在 JSON 语法损坏或顶层非 dict 时隔离备份；瞬态 OSError 重试后抛出，绝不误清健康主库；
- 强制 allow_nan=False，杜绝 NaN/Infinity 毒丸数据落盘；
- 基于 (st_mtime_ns, st_size) 的进程内读缓存（返回深拷贝），消除高频只读接口重复反序列化；
- 提供 update / mutate_key / put_many / delete_many 原子事务与批量方法，消除 TOCTOU 与写放大。
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import tempfile
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, TypeVar

if os.name == "nt":
    import msvcrt
else:
    import fcntl

T = TypeVar("T")

# 哨兵值：mutate_key 回调返回该值表示删除该键
DELETE_KEY = object()

# 按规范路径共享的进程内锁表与读缓存
_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: dict[Path, threading.RLock] = {}
_READ_CACHE: dict[Path, tuple[int, int, dict[str, Any]]] = {}
_PROCESS_LOCK_TLS = threading.local()

# 全局跨表维护锁：用于保护工艺创建/替换 ICC、永久删除与完整性修复之间的跨文件一致性
MAINTENANCE_LOCK = threading.RLock()

_WIN_RETRY_DELAYS = (0.005, 0.015, 0.04, 0.08)
_FILE_LOCK_TIMEOUT_S = 10.0


def _lock_for(path: Path) -> threading.RLock:
    resolved = path.resolve()
    with _LOCKS_GUARD:
        lock = _PATH_LOCKS.get(resolved)
        if lock is None:
            lock = threading.RLock()
            _PATH_LOCKS[resolved] = lock
        return lock


def _held_file_locks() -> dict[Path, int]:
    held = getattr(_PROCESS_LOCK_TLS, "held", None)
    if held is None:
        held = {}
        _PROCESS_LOCK_TLS.held = held
    return held


@contextlib.contextmanager
def interprocess_file_lock(
    target_path: Path,
    timeout: float = _FILE_LOCK_TIMEOUT_S,
) -> Iterator[None]:
    """跨平台跨进程排他协作文件锁（仅用于写路径，避免只读 dry-run 产生文件副作用）。

    同线程嵌套重入通过线程局部计数放行，避免 Windows ``msvcrt.locking`` 同进程自锁。
    """
    resolved = Path(target_path).resolve()
    lock_path = resolved.with_name(f".{resolved.name}.lock")
    held = _held_file_locks()
    depth = held.get(lock_path, 0)
    if depth > 0:
        held[lock_path] = depth + 1
        try:
            yield
        finally:
            held[lock_path] -= 1
            if held[lock_path] <= 0:
                held.pop(lock_path, None)
        return

    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    acquired = False
    deadline = time.monotonic() + max(0.1, float(timeout))
    sleep_s = 0.005
    try:
        if os.name == "nt":
            if os.fstat(fd).st_size == 0:
                os.write(fd, b"0")
            while True:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    acquired = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"等待跨进程文件锁超时: {lock_path}") from None
                    time.sleep(sleep_s)
                    sleep_s = min(0.05, sleep_s * 1.5)
        else:
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired = True
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"等待跨进程文件锁超时: {lock_path}") from None
                    time.sleep(sleep_s)
                    sleep_s = min(0.05, sleep_s * 1.5)

        held[lock_path] = 1
        yield
    finally:
        held.pop(lock_path, None)
        if acquired:
            try:
                if os.name == "nt":
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        try:
            os.close(fd)
        except OSError:
            pass


def _read_text_with_retry(path: Path) -> str:
    last_err: OSError | None = None
    for idx, delay in enumerate((0.0, *_WIN_RETRY_DELAYS)):
        if delay:
            time.sleep(delay)
        try:
            return path.read_text(encoding="utf-8")
        except FileNotFoundError:
            raise
        except OSError as exc:
            last_err = exc
            if idx == len(_WIN_RETRY_DELAYS):
                break
    assert last_err is not None
    raise last_err


def _replace_with_retry(src: Path, dst: Path) -> None:
    last_err: OSError | None = None
    for idx, delay in enumerate((0.0, *_WIN_RETRY_DELAYS)):
        if delay:
            time.sleep(delay)
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            last_err = exc
            if idx == len(_WIN_RETRY_DELAYS):
                break
    assert last_err is not None
    raise last_err


class JsonStore:
    """单文件 JSON 键值存储（原子写入，进程内+跨进程双层互斥，带 mtime 缓存）。

    支持固定 ``Path`` 或返回 ``Path`` 的零参工厂函数（用于跟随 ``COLORFORGE_DATA_DIR`` 运行期动态重定向）。
    """

    def __init__(self, path: Path | Callable[[], Path]) -> None:
        if callable(path):
            self._path_fn: Callable[[], Path] | None = path
            self._fixed_path: Path | None = None
        else:
            self._path_fn = None
            self._fixed_path = Path(path)

    @property
    def _path(self) -> Path:
        if self._path_fn is not None:
            return Path(self._path_fn())
        assert self._fixed_path is not None
        return self._fixed_path

    @property
    def _resolved(self) -> Path:
        return self._path.resolve()

    @property
    def _lock(self) -> threading.RLock:
        return _lock_for(self._path)

    @contextlib.contextmanager
    def _write_guard(self) -> Iterator[None]:
        with self._lock:
            with interprocess_file_lock(self._resolved):
                yield

    def _load_unlocked(self) -> dict[str, Any]:
        try:
            st = self._path.stat()
        except FileNotFoundError:
            _READ_CACHE.pop(self._resolved, None)
            return {}

        cached = _READ_CACHE.get(self._resolved)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return copy.deepcopy(cached[2])

        try:
            raw = _read_text_with_retry(self._path)
        except FileNotFoundError:
            _READ_CACHE.pop(self._resolved, None)
            return {}

        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            # 仅确定为 JSON 损坏时才隔离，避免将瞬态 OSError 误判为损坏
            self._quarantine_unlocked()
            _READ_CACHE.pop(self._resolved, None)
            return {}

        if not isinstance(data, dict):
            self._quarantine_unlocked()
            _READ_CACHE.pop(self._resolved, None)
            return {}

        try:
            st_after = self._path.stat()
            _READ_CACHE[self._resolved] = (
                st_after.st_mtime_ns,
                st_after.st_size,
                copy.deepcopy(data),
            )
        except OSError:
            _READ_CACHE.pop(self._resolved, None)
        return data

    def _quarantine_unlocked(self) -> None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = self._path.with_name(
            f"{self._path.name}.corrupt-{stamp}-{uuid.uuid4().hex[:6]}"
        )
        try:
            _replace_with_retry(self._path, backup)
        except OSError:
            pass

    def _flush_unlocked(self, data: dict[str, Any]) -> None:
        # 严格禁止 NaN/Infinity 落盘，防止永久破坏标准 JSON 序列化响应
        payload = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self._path.parent),
            prefix=f".{self._path.name}.",
            suffix=".tmp",
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            _replace_with_retry(tmp_path, self._path)
        except BaseException:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            _READ_CACHE.pop(self._resolved, None)
            raise

        try:
            st = self._path.stat()
            _READ_CACHE[self._resolved] = (
                st.st_mtime_ns,
                st.st_size,
                copy.deepcopy(data),
            )
        except OSError:
            _READ_CACHE.pop(self._resolved, None)

    def all(self) -> dict[str, Any]:
        with self._lock:
            return self._load_unlocked()

    def get(self, key: str) -> Any | None:
        with self._lock:
            return self._load_unlocked().get(key)

    def put(self, key: str, value: Any) -> None:
        with self._write_guard():
            data = self._load_unlocked()
            data[key] = value
            self._flush_unlocked(data)

    def put_many(self, items: dict[str, Any]) -> None:
        if not items:
            return
        with self._write_guard():
            data = self._load_unlocked()
            data.update(items)
            self._flush_unlocked(data)

    def delete(self, key: str) -> bool:
        with self._write_guard():
            data = self._load_unlocked()
            if key not in data:
                return False
            del data[key]
            self._flush_unlocked(data)
            return True

    def delete_many(self, keys: Iterable[str]) -> int:
        key_list = list(keys)
        if not key_list:
            return 0
        with self._write_guard():
            data = self._load_unlocked()
            removed = 0
            for key in key_list:
                if key in data:
                    del data[key]
                    removed += 1
            if removed:
                self._flush_unlocked(data)
            return removed

    def update(self, fn: Callable[[dict[str, Any]], T]) -> T:
        """在进程内与跨进程双锁内原子执行全表读-改-写。"""
        with self._write_guard():
            data = self._load_unlocked()
            before = json.dumps(data, ensure_ascii=False, sort_keys=True)
            result = fn(data)
            after = json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False)
            if after != before:
                self._flush_unlocked(data)
            return result

    def mutate_key(self, key: str, fn: Callable[[Any | None], Any]) -> Any:
        """在进程内与跨进程双锁内原子执行单键读-改-写（回调返回 DELETE_KEY 则删除该键）。"""
        with self._write_guard():
            data = self._load_unlocked()
            current = data.get(key)
            updated = fn(current)
            if updated is DELETE_KEY:
                if key in data:
                    del data[key]
                    self._flush_unlocked(data)
                return None
            data[key] = updated
            self._flush_unlocked(data)
            return copy.deepcopy(updated)
