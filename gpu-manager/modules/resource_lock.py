import errno
import fcntl
import hashlib
import os
import threading
import time
from contextlib import ExitStack, contextmanager
from functools import wraps


class GPULockTimeout(RuntimeError):
    """Raised when another process holds a GPU resource lock too long."""


_local = threading.local()


def _lock_path(bus_id: str, lock_dir: str = None) -> str:
    directory = lock_dir or os.environ.get("GPU_MANAGER_LOCK_DIR", "/run/lock/gpu-manager")
    os.makedirs(directory, mode=0o750, exist_ok=True)
    key = hashlib.sha256(str(bus_id).strip().lower().encode("utf-8")).hexdigest()[:16]
    return os.path.join(directory, f"gpu-{key}.lock")


@contextmanager
def gpu_lock(bus_id: str, timeout: float = 30.0, lock_dir: str = None):
    """Acquire an inter-process exclusive lock for one physical GPU."""
    held = getattr(_local, "held", None)
    if held is None:
        held = {}
        _local.held = held

    key = str(bus_id).strip().lower()
    if held.get(key):
        held[key] += 1
        try:
            yield
        finally:
            held[key] -= 1
        return

    path = _lock_path(bus_id, lock_dir=lock_dir)
    descriptor = open(path, "a+")
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                fcntl.flock(descriptor.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN):
                    raise
                if time.monotonic() >= deadline:
                    raise GPULockTimeout(f"Timed out waiting for GPU lock '{bus_id}'.")
                time.sleep(0.05)

        held[key] = 1
        try:
            yield
        finally:
            held.pop(key, None)
            fcntl.flock(descriptor.fileno(), fcntl.LOCK_UN)
    finally:
        descriptor.close()


def lock_gpu_operation(function):
    """Lock a method whose first argument is a GPU identifier."""
    @wraps(function)
    def wrapped(*args, **kwargs):
        identifier = kwargs.get("gpu_identifier")
        if identifier is None and args:
            identifier = args[0]
        if identifier is None:
            return function(*args, **kwargs)

        # Resolve before locking so aliases share the physical GPU lock.
        from .gpu_info import GPUInfoManager
        target = GPUInfoManager.find_gpu(identifier)
        if str(identifier).strip().lower() == "all":
            targets = sorted(
                GPUInfoManager.get_all_gpus(),
                key=lambda item: item.get("bus_id", ""),
            )
            try:
                with ExitStack() as stack:
                    for item in targets:
                        stack.enter_context(gpu_lock(item["bus_id"]))
                    return function(*args, **kwargs)
            except GPULockTimeout as exc:
                return {"status": "error", "code": "gpu_lock_timeout", "message": str(exc)}
            except OSError as exc:
                return {"status": "error", "code": "gpu_lock_error", "message": f"Unable to acquire GPU lock: {exc}"}
        if not target:
            return function(*args, **kwargs)
        try:
            with gpu_lock(target["bus_id"]):
                return function(*args, **kwargs)
        except GPULockTimeout as exc:
            return {"status": "error", "code": "gpu_lock_timeout", "message": str(exc)}
        except OSError as exc:
            return {"status": "error", "code": "gpu_lock_error", "message": f"Unable to acquire GPU lock: {exc}"}

    return wrapped
