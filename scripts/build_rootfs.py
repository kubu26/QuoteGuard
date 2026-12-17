"""Package the pinned Linux ARM64 OCI layers and approved QuoteGuard files."""

import argparse
import hashlib
import io
import json
import re
import sys
import tarfile
import zipfile
from contextlib import ExitStack
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
BASE_DIGEST = 'sha256:1fe519ebd04989f9d6927bfa447fb0767110a1f5934c9fc95d6cfafbfc358c90'
APP = 'usr/local/lib/quoteguard'
APP_FILES = ('model.py', 'quote_pdf.py', 'report_html.py', 'emit_report.py', 'isolation_check.py',
             'input_bytes.py', 'pdf_worker.py', 'source_lines.py')
WHEEL = 'pypdf-7.4.1-py3-none-any.whl'


def sha256(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def verified_blob(layout, digest):
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
        raise ValueError("Expected a SHA-256 OCI digest")
    expected = digest.removeprefix('sha256:')
    blob = layout / 'blobs' / 'sha256' / expected
    if sha256(blob) != expected:
        raise ValueError(f'OCI blob digest mismatch: {digest}')
    return blob


def image_layers(layout):
    manifest = json.loads(verified_blob(layout, BASE_DIGEST).read_bytes())
    config = json.loads(verified_blob(layout, manifest['config']['digest']).read_bytes())
    if (config['os'], config['architecture']) != ('linux', 'arm64'):
        raise ValueError("The pinned image must be Linux ARM64")
    return [verified_blob(layout, layer['digest']) for layer in manifest['layers']]


def member_path(value):
    path = PurePosixPath(value)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError(f'Invalid archive path: {value!r}')
    return str(path)


def apply_layer(entries, archive):
    lower = list(entries)
    layer_paths = {}
    for entry in archive:
        path = member_path(entry.name)
        name = PurePosixPath(path).name
        if not name.startswith('.wh.'):
            layer_paths[path] = (entry, archive)
            continue
        parent = PurePosixPath(path).parent
        if name == '.wh..wh..opq':
            hidden = [old for old in lower if parent in PurePosixPath(old).parents and old != str(parent)]
        else:
            target = str(parent / name.removeprefix('.wh.'))
            hidden = [old for old in lower if old == target or old.startswith(target + '/')]
        for old in hidden:
            entries.pop(old, None)
    for path, (entry, source) in layer_paths.items():
        if path in entries and not entry.isdir() and entries[path][0].isdir():
            for old in [key for key in entries if key.startswith(path + '/')]:
                del entries[old]
        entries.pop(path, None)
        entries[path] = (entry, source)


def write_rootfs(output, layers, files):
    """Flatten OCI metadata in memory and stream file bodies straight to tar."""
    with ExitStack() as context:
        entries = {}
        for path in layers:
            archive = context.enter_context(tarfile.open(path, 'r:*'))
            apply_layer(entries, archive)
        for path in entries:
            for parent in PurePosixPath(path).parents:
                if str(parent) in entries and not entries[str(parent)][0].isdir():
                    raise ValueError(f'Rootfs entry traverses a non-directory: {path}')
        for parent in ('usr', 'usr/local', 'usr/local/lib'):
            if parent not in entries or not entries[parent][0].isdir():
                raise ValueError(f'Missing Linux directory: {parent}')
        if any(path == APP or path.startswith(APP + '/') for path in entries):
            raise ValueError('Rootfs already contains QuoteGuard files')
        # A rootfs member may reference a file by hard link. Reject ambiguous
        # cross-layer hard links instead of silently changing their contents.
        hardlinks = []
        with tarfile.open(fileobj=output, mode='w|', format=tarfile.PAX_FORMAT) as target:
            for path, (entry, archive) in entries.items():
                if entry.islnk():
                    other = entries.get(member_path(entry.linkname))
                    if not other or not other[0].isreg() or other[1] is not archive:
                        raise ValueError(f'Unsupported OCI hard link: {path}')
                    hardlinks.append(entry)
                elif entry.isreg():
                    with archive.extractfile(entry) as body:
                        target.addfile(entry, body)
                else:
                    target.addfile(entry)
            for entry in hardlinks:
                target.addfile(entry)
            directories = {APP} | {str(parent) for name in files for parent in PurePosixPath(APP, name).parents
                                   if parent.is_relative_to(APP)}
            for name in sorted(directories):
                entry = tarfile.TarInfo(name)
                entry.type, entry.mode = tarfile.DIRTYPE, 0o555
                target.addfile(entry)
            for name, data in files.items():
                entry = tarfile.TarInfo(APP + '/' + name)
                entry.mode, entry.size = 0o444, len(data)
                target.addfile(entry, io.BytesIO(data))


def approved_files(project):
    model = project / 'cost_model'
    return {name: (model / name).read_bytes() for name in APP_FILES}


def pinned_pdf_library(project):
    wheel = project / '.openclaw/vendor' / WHEEL
    lock = (project / 'cost_model/pdf-requirements.txt').read_text()
    pinned = re.search(r'^pypdf==7\.4\.1 --hash=sha256:([0-9a-f]{64})$', lock, re.M)
    if pinned is None or sha256(wheel) != pinned[1]:
        raise ValueError("pypdf wheel does not match the pinned SHA-256")
    with zipfile.ZipFile(wheel) as archive:
        return {'vendor/' + member_path(item.filename): archive.read(item)
                for item in archive.infolist() if not item.is_dir()}



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('oci_layout', type=Path, help='Local OCI blob directory for the pinned image')
    parser.add_argument('output', type=Path, help='New .tar file inside QuoteGuard/.openclaw')
    args = parser.parse_args()
    output = args.output.resolve()
    if not output.is_relative_to(ROOT / '.openclaw') or output.suffix != '.tar':
        parser.error("Choose a new .tar file under QuoteGuard/.openclaw")
    files = approved_files(ROOT) | pinned_pdf_library(ROOT)
    layers = image_layers(args.oci_layout)
    with output.open('xb') as stream:
        try:
            write_rootfs(stream, layers, files)
        except BaseException:
            output.unlink()
            raise
    print(sha256(output), output)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, tarfile.TarError) as error:
        sys.exit(f'Rootfs build failed: {error}')
