"""Run on the Mac before recreating the VM. Export one strictly checked report."""

import argparse
import hashlib
import os
import re
import selectors
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'cost_model'))
from report_html import MAX_REPORT_BYTES, validate

TIMEOUT_SECONDS = 30


def collect(command, maximum=MAX_REPORT_BYTES):
    deadline = time.monotonic() + TIMEOUT_SECONDS
    with subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
        try:
            data = bytearray()
            with selectors.DefaultSelector() as selector:
                selector.register(child.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise ValueError("Report export timed out")
                    chunk = os.read(child.stdout.fileno(), min(16384, maximum + 1 - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > maximum:
                        raise ValueError("Report exceeds the Mac export limit")
            if child.wait(timeout=max(0, deadline - time.monotonic())) != 0:
                raise ValueError("OpenShell could not read the fixed guest report")
            return bytes(data)
        finally:
            if child.poll() is None:
                child.kill()


def publish(data, reports):
    validate(data)
    reports.mkdir(mode=0o700, exist_ok=True)
    directory = os.open(reports, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    timestamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    filename = f'quoteguard-{timestamp}.html'
    # The exclusive hard link publishes only complete validated bytes.
    tmp_name = '.export-' + timestamp
    try:
        fd = os.open(tmp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, 'wb') as report:
                report.write(data)
                report.flush()
                os.fsync(report.fileno())
            os.link(tmp_name, filename, src_dir_fd=directory, dst_dir_fd=directory)
        finally:
            os.unlink(tmp_name, dir_fd=directory)
    finally:
        os.close(directory)
    return reports / filename


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sandbox', help='Name of the existing QuoteGuard OpenShell sandbox')
    parser.add_argument('--run', help='Export the single report created by this run')
    parser.add_argument('--demo', action='store_true', help='Publish a synthetic demo in reports/')
    parser.add_argument('--expect-sha256', help='SHA-256 received from the fixed guest report command')
    args = parser.parse_args()
    name = args.sandbox
    if not re.fullmatch(r'oc-[a-z0-9]{16}', name):
        parser.error('Expected the integration sandbox name')
    command = ['/bin/sh', str(ROOT / '.openclaw/openshell/local'), 'cli', '--gateway',
               'openshell', 'sandbox', 'exec', name, '--no-tty', '--no-login-shell', '--',
               '/usr/local/bin/python3.13', '-I', '-B',
               '/usr/local/lib/quoteguard/emit_report.py']
    if args.run:
        if not re.fullmatch(r'[0-9a-f]{24}', args.run):
            parser.error('Invalid report ID')
        command.append(args.run)
    data = collect(command)
    if args.expect_sha256 is None or hashlib.sha256(data).hexdigest() != args.expect_sha256:
        raise ValueError("Guest report SHA-256 mismatch or absent receipt")
    destination = ROOT / ('reports' if args.demo else '.openclaw/quoteguard-private/reports')
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    print(publish(data, destination))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        sys.exit(f'Export failed: {error}')
