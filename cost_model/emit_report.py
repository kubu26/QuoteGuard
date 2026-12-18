"""Stream one bounded guest output selected by the operator."""

import os
import re
import stat
import sys

sys.path.insert(0, os.path.dirname(__file__))
from input_bytes import MAX_BATCH_TEXT_BYTES, MAX_PDF_DIAGNOSTIC_BYTES, PDF_JOB_ACTIONS
from report_html import MAX_REPORT_BYTES


def read_report(directory, run=None, *, text_batch=False, pdf_action=None):
    if run is not None and not re.fullmatch(r'[0-9a-f]{24}', run):
        raise ValueError("Invalid report ID")
    if text_batch and not run:
        raise ValueError("Expected a text batch ID")
    name = run + ('.json' if text_batch else '.html') if run else 'report.html'
    maximum = MAX_BATCH_TEXT_BYTES if text_batch else MAX_REPORT_BYTES
    if pdf_action is not None:
        if not run or pdf_action not in PDF_JOB_ACTIONS or text_batch:
            raise ValueError("Invalid PDF diagnostic request")
        name = f'{run}-{pdf_action}-pdf-failures.json'
        maximum = MAX_PDF_DIAGNOSTIC_BYTES
    try:
        return read_output(directory, name, maximum)
    except FileNotFoundError:
        if pdf_action is not None:
            return b'{}'
        raise


def read_output(directory, name, maximum):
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
                if metadata.st_size > maximum:
                    raise ValueError("Guest report exceeds the export limit")
                data = report.read(maximum + 1)
                if not data or len(data) > maximum:
                    raise ValueError("Guest report is empty or oversized")
                return data
        finally:
            os.close(child)
    finally:
        os.close(parent)


if __name__ == '__main__':
    try:
        args = sys.argv[1:]
        if len(args) == 3 and args[0] == '--pdf-failures':
            data = read_report('/sandbox', args[1], pdf_action=args[2])
        else:
            text_batch = bool(args and args[0] == '--text-batch')
            if text_batch:
                args = args[1:]
            if len(args) > 1:
                raise ValueError("Expected at most one report ID")
            data = read_report('/sandbox', next(iter(args), None), text_batch=text_batch)
        sys.stdout.buffer.write(data)
    except (ValueError, OSError):
        sys.exit('No valid guest report available for export')
