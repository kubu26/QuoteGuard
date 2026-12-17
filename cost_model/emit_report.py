"""Guest entry point for the operator's single-file export."""

import os
import re
import stat
import sys

sys.path.insert(0, os.path.dirname(__file__))
from report_html import MAX_REPORT_BYTES


def read_report(directory, run=None):
    if run is not None and not re.fullmatch(r'[0-9a-f]{24}', run):
        raise ValueError("Invalid report ID")
    name = run + '.html' if run else 'report.html'
    directory_flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    parent = os.open(directory, directory_flags)
    try:
        child = os.open('out', directory_flags, dir_fd=parent)
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=child)
            with os.fdopen(fd, 'rb') as report:
                metadata = os.fstat(report.fileno())
                if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
                    raise ValueError("Expected one regular report file")
                if metadata.st_size > MAX_REPORT_BYTES:
                    raise ValueError("Guest report exceeds the export limit")
                data = report.read(MAX_REPORT_BYTES + 1)
                if not data or len(data) > MAX_REPORT_BYTES:
                    raise ValueError("Guest report is empty or oversized")
                return data
        finally:
            os.close(child)
    finally:
        os.close(parent)


if __name__ == '__main__':
    try:
        if len(sys.argv) > 2:
            raise ValueError("Expected at most one report ID")
        sys.stdout.buffer.write(read_report('/sandbox', sys.argv[1] if len(sys.argv) == 2 else None))
    except (ValueError, OSError):
        sys.exit('No valid guest report available for export')
