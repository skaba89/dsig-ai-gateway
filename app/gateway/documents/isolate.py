"""Execution isolee de l'extraction (V05).

Chaque document est traite dans un processus enfant ``spawn`` avec :
- un delai maximal (le processus est tue au-dela) ;
- sous Linux, un plafond de memoire virtuelle (RLIMIT_AS) et de temps CPU.
Un fichier malveillant ou pathologique ne peut donc ni bloquer ni faire
tomber la passerelle ou le worker.
"""
from __future__ import annotations

import multiprocessing as mp
import os
import sys

from ..contracts import OcrResult
from .validate import Rejected

TIMEOUT_S = int(os.getenv("OCR_TIMEOUT_S", "180"))
MEM_LIMIT_MB = int(os.getenv("OCR_MEM_LIMIT_MB", "1024"))


def _child(conn, data: bytes, filename: str | None, max_bytes: int, mem_mb: int, cpu_s: int,
           verify_critical: bool) -> None:
    if sys.platform.startswith("linux"):
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (mem_mb * 1024 * 1024,) * 2)
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s))
    try:
        from .extract import extract

        conn.send(("ok", extract(data, filename, max_bytes, verify_critical=verify_critical).model_dump()))
    except Rejected as exc:
        conn.send(("rejected", exc.code))
    except MemoryError:
        conn.send(("rejected", "resource_limit"))
    except Exception as exc:  # noqa: BLE001
        conn.send(("error", type(exc).__name__))
    finally:
        conn.close()


class ExtractionFailed(Exception):
    pass


def extract_isolated(data: bytes, filename: str | None, max_bytes: int,
                     timeout_s: int = TIMEOUT_S, mem_mb: int = MEM_LIMIT_MB, *,
                     verify_critical: bool = False) -> OcrResult:
    ctx = mp.get_context("spawn")
    parent, child = ctx.Pipe(duplex=False)
    proc = ctx.Process(
        target=_child, args=(child, data, filename, max_bytes, mem_mb, timeout_s, verify_critical),
        daemon=True,
    )
    proc.start()
    child.close()
    try:
        if not parent.poll(timeout_s):
            raise Rejected("processing_timeout")
        try:
            status, value = parent.recv()
        except EOFError:
            raise Rejected("resource_limit") from None  # enfant tue (memoire/CPU)
    finally:
        if proc.is_alive():
            proc.kill()
        proc.join(5)
        parent.close()
    if status == "ok":
        return OcrResult.model_validate(value)
    if status == "rejected":
        raise Rejected(value)
    raise ExtractionFailed(value)
