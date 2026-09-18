import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gpu-manager"))

from modules.resource_lock import GPULockTimeout, gpu_lock


class ResourceLockTests(unittest.TestCase):
    def test_same_gpu_lock_is_reentrant(self):
        with tempfile.TemporaryDirectory() as lock_dir:
            with gpu_lock("0000:3b:00.0", lock_dir=lock_dir):
                with gpu_lock("0000:3b:00.0", lock_dir=lock_dir):
                    self.assertEqual(len(os.listdir(lock_dir)), 1)

    def test_second_thread_times_out_for_same_gpu(self):
        with tempfile.TemporaryDirectory() as lock_dir:
            outcome = []

            def contender():
                try:
                    with gpu_lock("0000:3b:00.0", timeout=0.1, lock_dir=lock_dir):
                        outcome.append("acquired")
                except GPULockTimeout:
                    outcome.append("timeout")

            with gpu_lock("0000:3b:00.0", lock_dir=lock_dir):
                thread = threading.Thread(target=contender)
                thread.start()
                thread.join()

            self.assertEqual(outcome, ["timeout"])

    def test_different_gpus_can_be_locked_independently(self):
        with tempfile.TemporaryDirectory() as lock_dir:
            with gpu_lock("0000:3b:00.0", lock_dir=lock_dir):
                with gpu_lock("0000:d8:00.0", lock_dir=lock_dir):
                    self.assertEqual(len(os.listdir(lock_dir)), 2)


if __name__ == "__main__":
    unittest.main()
