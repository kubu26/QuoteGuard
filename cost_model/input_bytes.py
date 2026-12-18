"""Bounded byte reads and transport limits shared by the Mac and guest."""

import os
import stat

MAX_PDF_BYTES = 5 * 1024 * 1024
MAX_PAGES = 12
MAX_TEXT_BYTES = 64 * 1024
MAX_EXTRACTION_BYTES = MAX_TEXT_BYTES * 4
MAX_BATCH_TEXT_BYTES = MAX_EXTRACTION_BYTES * 8
MAX_PDF_DIAGNOSTIC_BYTES = 1024
PDF_JOB_ACTIONS = ('extract', 'findings', 'report')
WORKER_MEMORY_EXIT = 70
WORKER_IMPORT_EXIT = 71


def read_regular_bytes(path, max_bytes=MAX_PDF_BYTES):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError("Input is not a regular file")
        data = source.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("Input exceeds its size limit")
    return data
