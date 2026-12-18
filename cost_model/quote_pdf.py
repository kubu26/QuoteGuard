"""Run each PDF reader in an independent, memory-limited guest process."""

import json
import os
import selectors
import subprocess
import sys
import time
from pathlib import Path

from input_bytes import MAX_EXTRACTION_BYTES, WORKER_IMPORT_EXIT, WORKER_MEMORY_EXIT

WORKER = Path(__file__).with_name('pdf_worker.py')
PDF_TIMEOUT_SECONDS = 6
PIPE_READ_BYTES = 4096
EXIT_REASONS = {WORKER_MEMORY_EXIT: 'memory', WORKER_IMPORT_EXIT: 'import error'}


class OutputLimit(ValueError):
    """The worker produced more extraction data than the guest can accept."""


def read_worker_output(process, pdf, deadline):
    pending = memoryview(pdf)
    output = bytearray()
    with selectors.DefaultSelector() as selector:
        for pipe in (process.stdin, process.stdout, process.stderr):
            os.set_blocking(pipe.fileno(), False)
        selector.register(process.stdin, selectors.EVENT_WRITE)
        selector.register(process.stdout, selectors.EVENT_READ)
        selector.register(process.stderr, selectors.EVENT_READ)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not (ready := selector.select(remaining)):
                raise TimeoutError
            for key, event in ready:
                stream = key.fileobj
                try:
                    if event == selectors.EVENT_WRITE:
                        try:
                            written = os.write(key.fd, pending[:16384]) if pending else 0
                            pending = pending[written:]
                        except BrokenPipeError:
                            pending = pending[len(pending):]
                        if pending:
                            continue
                    else:
                        chunk = os.read(key.fd, PIPE_READ_BYTES)
                        if chunk and stream is process.stdout:
                            if len(output) + len(chunk) > MAX_EXTRACTION_BYTES:
                                raise OutputLimit
                            output.extend(chunk)
                        # Drain stderr in 4 KiB chunks without retaining any text.
                        if chunk:
                            continue
                except BlockingIOError:
                    continue
                selector.unregister(stream)
                stream.close()
    return output


def read_pdf(pdf, *, on_failure=None):
    deadline = time.monotonic() + PDF_TIMEOUT_SECONDS
    try:
        with subprocess.Popen([sys.executable, '-I', '-B', str(WORKER)], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            try:
                output = read_worker_output(process, pdf, deadline)
                status = process.wait(timeout=max(0, deadline - time.monotonic()))
            finally:
                if process.poll() is None:
                    process.kill()
        if status == 0:
            try:
                return json.loads(output)
            except (ValueError, RecursionError):
                reason = 'invalid output'
        else:
            reason = EXIT_REASONS.get(status, f'signal {-status}' if status < 0 else f'exit {status}')
    except (TimeoutError, subprocess.TimeoutExpired):
        reason = 'timeout'
    except OutputLimit:
        reason = 'output limit'
    except OSError as error:
        reason = f'launch error {error.errno or 0}'
    if on_failure is not None:
        on_failure(reason)
    return None
