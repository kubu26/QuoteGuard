"""Run each PDF reader in an independent, memory-limited guest process."""

import json
import subprocess
import sys
from pathlib import Path

from input_bytes import MAX_EXTRACTION_BYTES

WORKER = Path(__file__).with_name('pdf_worker.py')
PDF_TIMEOUT_SECONDS = 6


def read_pdf(pdf):
    try:
        process = subprocess.run(
            [sys.executable, '-I', '-B', str(WORKER)], input=pdf, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=PDF_TIMEOUT_SECONDS, check=True,
        )
        if len(process.stdout) > MAX_EXTRACTION_BYTES:
            return None
        return json.loads(process.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
