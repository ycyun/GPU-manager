import os
import tempfile


# The production default is /run/lock; tests use an isolated writable directory.
os.environ.setdefault("GPU_MANAGER_LOCK_DIR", tempfile.mkdtemp(prefix="gpu-manager-locks-"))
