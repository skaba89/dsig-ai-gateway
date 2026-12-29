"""Run trusted, noninteractive agent commands with a process-tree deadline.

The guard inherits stdout/stderr. It is not a sandbox. POSIX children must
stay in the original process group. Windows requires permission to use a job.
"""

import argparse
import math
import os
import signal
import subprocess
import sys
from contextlib import contextmanager


@contextmanager
def _windows_job():
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = wintypes.HANDLE

    def bind(name, result, *args):
        func = getattr(kernel, name)
        func.argtypes = args
        func.restype = result
        return func

    create = bind("CreateJobObjectW", handle, ctypes.c_void_p, wintypes.LPCWSTR)
    assign = bind("AssignProcessToJobObject", wintypes.BOOL, handle, handle)
    terminate = bind("TerminateJobObject", wintypes.BOOL, handle, wintypes.UINT)
    close = bind("CloseHandle", wintypes.BOOL, handle)
    job = create(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())

    def attach(child):
        if not assign(job, int(child._handle)):
            raise ctypes.WinError(ctypes.get_last_error())

    try:
        yield attach
    finally:
        try:
            if not terminate(job, 124):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            close(job)


# Windows must attach the helper before the actual command can spawn children.
_HELPER = """import subprocess, sys
if sys.stdin.buffer.read(1) != b'1':
    sys.exit(125)
sys.exit(subprocess.call(sys.argv[1:], stdin=subprocess.DEVNULL))
"""


def run_guarded(argv, timeout, *, cwd=None):
    """Return the command exit code or raise TimeoutExpired after cleanup."""
    if not isinstance(argv, (list, tuple)) or not argv or not argv[0]:
        raise ValueError("expected an executable and argument list")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("expected a finite positive timeout")
    if os.name == "nt":
        command = [sys.executable, "-I", "-S", "-c", _HELPER, *argv]
        with subprocess.Popen(command, cwd=cwd, stdin=subprocess.PIPE) as child:  # noqa: S603
            try:
                with _windows_job() as attach:
                    attach(child)
                    child.stdin.write(b"1")
                    child.stdin.close()
                    return child.wait(timeout)
            finally:
                child.kill()
    with subprocess.Popen(  # noqa: S603
        argv, cwd=cwd, stdin=subprocess.DEVNULL, start_new_session=True
    ) as child:
        try:
            return child.wait(timeout)
        finally:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=float, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    try:
        return run_guarded(command, args.timeout)
    except subprocess.TimeoutExpired:
        return 124
    except (ValueError, OSError):
        print("Cannot start or supervise the command", file=sys.stderr)
        return 125


if __name__ == "__main__":
    sys.exit(main())
