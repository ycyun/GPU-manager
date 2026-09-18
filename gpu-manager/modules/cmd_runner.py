import subprocess
import sys

DEBUG_MODE = False

def run_cmd(cmd: list, check: bool = False, capture_output: bool = True, text: bool = True, timeout: float = 30.0) -> subprocess.CompletedProcess:
    global DEBUG_MODE
    if DEBUG_MODE:
        cmd_str = " ".join(cmd) if isinstance(cmd, list) else str(cmd)
        print(f"[DEBUG] Executing: {cmd_str}", file=sys.stderr)

    try:
        res = subprocess.run(cmd, capture_output=capture_output, text=text, timeout=timeout)
    except FileNotFoundError as exc:
        res = subprocess.CompletedProcess(cmd, 127, "", f"command not found: {exc.filename}")
        if check:
            raise subprocess.CalledProcessError(res.returncode, cmd, output=res.stdout, stderr=res.stderr)
    except PermissionError as exc:
        res = subprocess.CompletedProcess(cmd, 126, "", f"permission denied: {exc.filename or cmd[0]}")
        if check:
            raise subprocess.CalledProcessError(res.returncode, cmd, output=res.stdout, stderr=res.stderr)
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or ""
        stderr = exc.stderr or ""
        if isinstance(stdout, bytes):
            stdout = stdout.decode(errors="replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode(errors="replace")
        res = subprocess.CompletedProcess(cmd, 124, stdout, f"command timed out after {timeout}s: {stderr}".strip())
        if check:
            raise subprocess.CalledProcessError(res.returncode, cmd, output=res.stdout, stderr=res.stderr)

    if DEBUG_MODE:
        print(f"[DEBUG] Return code: {res.returncode}", file=sys.stderr)
        if res.stdout and res.stdout.strip():
            print(f"[DEBUG] Stdout:\n{res.stdout.strip()}", file=sys.stderr)
        if res.stderr and res.stderr.strip():
            print(f"[DEBUG] Stderr:\n{res.stderr.strip()}", file=sys.stderr)

    if check and res.returncode != 0:
        raise subprocess.CalledProcessError(res.returncode, cmd, output=res.stdout, stderr=res.stderr)

    return res
