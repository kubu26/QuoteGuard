"""Guest entry point for the operator's single-file export."""

import os
import stat
import sys

sys.path.insert(0, os.path.dirname(__file__))
from report_html import MAX_REPORT_BYTES


def read_report(directory):
    directory_flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    parent = os.open(directory, directory_flags)
    try:
        child = os.open('out', directory_flags, dir_fd=parent)
        try:
            fd = os.open('report.html', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=child)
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
        sys.stdout.buffer.write(read_report('/sandbox'))
    except (ValueError, OSError):
        sys.exit('No valid guest report available for export')
