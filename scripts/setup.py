"""Prepare QuoteGuard in a fresh Apple Silicon checkout without signing in."""

import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import secrets
import shlex
import shutil
import socket
import ssl
import subprocess
import sys
import tarfile
import tempfile
import urllib.parse
import urllib.request

from build_rootfs import BASE_DIGEST, WHEEL, approved_files, pinned_pdf_library, sha256

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / 'setup'
STATE = ROOT / '.openclaw'
SHELL = STATE / 'openshell'
BIN = SHELL / 'bin'
CONFIG = SHELL / 'config'
TLS = SHELL / 'tls'
PLUGIN = TEMPLATES / 'openshell-plugin'
DOWNLOADS = SHELL / 'downloads'
OCI = SHELL / 'm4/oci'
ROOTFS = SHELL / 'm5/quoteguard-rootfs.tar'
REGISTRATION = CONFIG / 'openshell/gateways/openshell'
PACKAGE_CACHE = STATE / 'npm-cache'
SETUP_LOG = STATE / 'setup-build.log'
GATEWAY_PORT = 17670
CA_BUNDLE = Path('/etc/ssl/cert.pem')

TOOLS = ('node', 'npm', 'zstd', 'clang', 'make', 'tar', 'openssl', 'codesign')
EXT_TOOLS = {'mke2fs': 'misc/mke2fs', 'e2fsck': 'e2fsck/e2fsck', 'debugfs': 'debugfs/debugfs'}
HOOKS = {
    'preinstall': ('scripts/preinstall-package-manager-warning.mjs',
                   'checks Node and the package manager'),
    'postinstall': ('scripts/postinstall-bundled-plugins.mjs',
                    'cleans stale files in the package and checks the locked native fs-safe add-on'),
}


def say(message):
    print(message, flush=True)


def other_checkout_state(path):
    """Return the state folder of another QuoteGuard checkout if it holds path."""
    resolved = Path(path).resolve()
    # The launcher marks a checkout, so an ordinary ~/.openclaw install stays usable.
    return next((folder for folder in (resolved, *resolved.parents)
                 if folder.name == STATE.name and folder != STATE
                 and os.path.isfile(folder.parent / 'quoteclaw')), None)


def ensure_clone_path(path):
    resolved = path.resolve()
    if other_checkout_state(resolved):
        raise ValueError(f'Path points into the state of another QuoteGuard checkout: {resolved}')
    if not resolved.is_relative_to(ROOT):
        raise ValueError(f'Path escapes the clone: {resolved}')
    return resolved


def paths():
    names = {
        'state': STATE, 'home': STATE / 'home', 'temp': STATE / 'tmp',
        'OpenClaw config': STATE / 'openclaw.json', 'OpenClaw worker temp': STATE / 'tmp',
        'OpenClaw credentials': STATE / 'client/credentials.sqlite',
        'OpenClaw agent state': STATE / 'agents/main/agent',
        'OpenClaw transcript': STATE / 'agents/main/agent/openclaw-agent.sqlite',
        'OpenClaw compile cache': STATE / 'node-cache',
        'npm cache': PACKAGE_CACHE, 'npm packages': ROOT / 'node_modules',
        'npm user config': STATE / 'home/npm-user.conf',
        'npm global config': STATE / 'home/npm-global.conf',
        'OpenClaw binary': ROOT / 'node_modules/.bin/openclaw',
        'OpenShell launcher': SHELL / 'local', 'OpenShell binaries': BIN,
        'XDG config': CONFIG, 'XDG cache': SHELL / 'cache',
        'XDG data': SHELL / 'data', 'XDG state': SHELL / 'state',
        'XDG runtime': SHELL / 'run', 'OpenShell temp': SHELL / 'tmp',
        'gateway config': CONFIG / 'gateway.toml', 'policy': CONFIG / 'deny.yaml',
        'ext4 config': CONFIG / 'mke2fs.conf', 'gateway registration': REGISTRATION / 'metadata.json',
        'gateway client credentials': REGISTRATION / 'mtls', 'TLS': TLS,
        'TLS CA': TLS / 'ca.crt', 'TLS server': TLS / 'server', 'TLS client': TLS / 'client',
        'TLS CA private file': TLS / 'ca.key',
        'TLS server certificate': TLS / 'server/tls.crt', 'TLS server private file': TLS / 'server/tls.key',
        'TLS client certificate': TLS / 'client/tls.crt', 'TLS client private file': TLS / 'client/tls.key',
        'gateway signing material': TLS / 'jwt',
        'gateway signing file': TLS / 'jwt/signing.pem', 'gateway public file': TLS / 'jwt/public.pem',
        'gateway signing ID': TLS / 'jwt/kid', 'gateway client CA': REGISTRATION / 'mtls/ca.crt',
        'gateway client certificate': REGISTRATION / 'mtls/tls.crt',
        'gateway client private file': REGISTRATION / 'mtls/tls.key',
        'gateway private state': SHELL / 'state/openshell/gateway',
        'plugin lockfile': PLUGIN / 'package-lock.json',
        'plugin': PLUGIN / 'node_modules/@openclaw/openshell-sandbox',
        'downloads': DOWNLOADS, 'OCI blobs': OCI / 'blobs/sha256',
        'pypdf wheel': STATE / 'vendor' / WHEEL, 'rootfs': ROOTFS,
        'VM state': SHELL / 'vm', 'agent workspace': SHELL / 'm5/agent-workspace',
        'workspace seed': SHELL / 'm5/seed', 'diagnostics': SHELL / 'm5/diagnostics',
        'private output': STATE / 'quoteguard-private', 'setup build log': SETUP_LOG,
    }
    for label, path in names.items():
        say(f'{label} = {ensure_clone_path(path)}')


def run(argv, *, cwd=ROOT, env=None, quiet=False, logged=False):
    argv = list(map(str, argv))
    if logged:
        with SETUP_LOG.open('ab') as log:
            log.write((shlex.join(argv) + '\n').encode())
            log.flush()
            subprocess.run(argv, cwd=cwd, env=env, check=True, stdout=log, stderr=subprocess.STDOUT)
        return ''
    options = {'capture_output': True, 'text': True} if quiet else {}
    result = subprocess.run(argv, cwd=cwd, env=env, check=True, **options)
    return result.stdout.strip() if quiet else ''


def preflight():
    say('Tested versions: Python 3.13.16, Node 26.13.1, OpenClaw 2026.12.14, OpenShell 0.1.12.')
    interpreter = Path(sys.executable).resolve()
    say(f'Python {platform.python_version()} = {interpreter}')
    if other_checkout_state(interpreter):
        raise ValueError(f'Python comes from the state of another QuoteGuard checkout: {interpreter}')
    if sys.version_info < (3, 11):
        raise ValueError('Python 3.11 or higher is required')
    if (platform.system(), platform.machine()) != ('Darwin', 'arm64'):
        raise ValueError('This setup targets Apple Silicon macOS')
    paths()
    for entry in os.environ.get('PATH', '').split(os.pathsep):
        if other_checkout_state(entry):
            raise ValueError(f'PATH contains the state of another QuoteGuard checkout: {entry}')
    for tool in TOOLS:
        executable = shutil.which(tool)
        if not executable:
            raise ValueError(f'Missing host prerequisite: {tool}')
        resolved = Path(executable).resolve()
        if other_checkout_state(resolved):
            raise ValueError(f'Host tool comes from the state of another QuoteGuard checkout: {tool}')
        say(f'{tool} = {resolved}')
    node = run(['node', '--version'], quiet=True)
    say(f'Node {node} (engine: >=24.16.0 <25 or >=26.1.0)')
    version = tuple(map(int, node.removeprefix('v').split('.')))
    if not ((24, 16, 0) <= version < (25, 0, 0) or version >= (26, 1, 0)):
        raise ValueError('Node version is outside the pinned OpenClaw engine range')
    if shutil.disk_usage(ROOT).free < 5 * 1024**3:
        raise ValueError('Need at least 5 GiB of immediately free disk space')
    with socket.socket() as probe:
        if probe.connect_ex(('127.0.0.1', GATEWAY_PORT)) == 0:
            raise ValueError('The OpenShell Gateway port must be free before setup')


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + '\n')


def prepare_dirs():
    for directory in (
        STATE / 'home', STATE / 'tmp', STATE / 'node-cache', PACKAGE_CACHE,
        BIN, CONFIG, DOWNLOADS, OCI / 'blobs/sha256', ROOTFS.parent, ROOTFS.parent / 'seed',
        ROOTFS.parent / 'agent-workspace', PLUGIN, REGISTRATION / 'mtls', SHELL / 'cache',
        SHELL / 'data', SHELL / 'state', SHELL / 'run', SHELL / 'tmp', SHELL / 'vm',
        TLS / 'client', TLS / 'server', TLS / 'jwt', STATE / 'vendor',
    ):
        ensure_clone_path(directory).mkdir(parents=True, exist_ok=True)


def download(url, expected, destination, *, headers=None):
    ensure_clone_path(destination)
    if not re.fullmatch(r'[0-9a-f]{64}', expected) or urllib.parse.urlsplit(url).scheme != 'https':
        raise ValueError('Each download needs an HTTPS URL and a pinned SHA-256')
    if destination.exists():
        if sha256(destination) != expected:
            raise ValueError(f'SHA-256 mismatch in cache: {destination.name}')
        return
    request = urllib.request.Request(url)
    for key, value in (headers or {}).items():
        request.add_unredirected_header(key, value)
    with tempfile.NamedTemporaryFile(dir=destination.parent) as work:
        with urllib.request.urlopen(request, timeout=90, context=ssl.create_default_context(cafile=CA_BUNDLE)) as response:
            if urllib.parse.urlsplit(response.geturl()).scheme != 'https':
                raise ValueError('Download redirected away from HTTPS')
            shutil.copyfileobj(response, work)
        work.flush()
        if sha256(Path(work.name)) != expected:
            raise ValueError(f'SHA-256 mismatch: {destination.name}')
        with destination.open('xb') as output:
            work.seek(0)
            shutil.copyfileobj(work, output)


def configure_local():
    env = dict(PATH=os.environ['PATH'], HOME=str(STATE / 'home'), TMPDIR=str(STATE / 'tmp'),
               XDG_CACHE_HOME=str(SHELL / 'cache'), XDG_CONFIG_HOME=str(CONFIG),
               XDG_DATA_HOME=str(SHELL / 'data'), XDG_STATE_HOME=str(SHELL / 'state'),
               XDG_RUNTIME_DIR=str(SHELL / 'run'), HOMEBREW_NO_AUTO_UPDATE='1',
               HOMEBREW_NO_ANALYTICS='1', npm_config_cache=str(PACKAGE_CACHE),
               npm_config_registry='https://registry.npmjs.org/', npm_config_global='false',
               npm_config_userconfig=str(STATE / 'home/npm-user.conf'),
               npm_config_globalconfig=str(STATE / 'home/npm-global.conf'))
    return env


def prepare_npm(env):
    for path in (ROOT, PLUGIN):
        run(['npm', 'ci', '--ignore-scripts', '--include=optional', '--no-audit', '--no-fund'], cwd=path, env=env)
    package = ROOT / 'node_modules/openclaw'
    pinned = json.loads((ROOT / 'package.json').read_text())['dependencies']['openclaw']
    installed = json.loads((package / 'package.json').read_text())
    binding = ROOT / 'node_modules/@openclaw/fs-safe-darwin-arm64/fs-safe-native.node'
    if installed['version'] != pinned or not binding.is_file():
        raise ValueError('The locked OpenClaw version or ARM64 fs-safe add-on is missing')
    for hook, (script, description) in HOOKS.items():
        if installed['scripts'].get(hook) != f'node {script}':
            raise ValueError(f'Unexpected OpenClaw hook: {hook}')
        say(f'OpenClaw {hook} {script} — {description}.')
    for hook in HOOKS:
        run(['npm', '--ignore-scripts', 'run', hook], cwd=package, env=env)


def prepare_openshell(dependencies):
    version = dependencies['openshell_version']
    base = f'https://github.com/ai-openshell/openshell/releases/download/v{version}'
    (SHELL / 'local').write_bytes((TEMPLATES / 'openshell-local.sh').read_bytes())
    for binary, expected in dependencies['openshell_assets'].items():
        name = f'{binary}-aarch64-apple-darwin.tar.gz'
        archive = DOWNLOADS / name
        download(f'{base}/{name}', expected, archive)
        with tarfile.open(archive, 'r:gz') as tar:
            member = tar.getmember(binary)
            if not member.isfile():
                raise ValueError(f'Expected a regular release binary: {binary}')
            target = ensure_clone_path(BIN / binary)
            with tar.extractfile(member) as source, target.open('wb') as output:
                shutil.copyfileobj(source, output)
            target.chmod(0o700)
    signing = ['/usr/bin/codesign', '--force', '--sign', '-', '--entitlements',
               TEMPLATES / 'hypervisor.plist', BIN / 'openshell-driver-vm']
    entitlements = Path(signing[-2]).read_bytes()
    if plistlib.loads(entitlements) != {'com.apple.security.hypervisor': True}:
        raise ValueError('Unexpected driver entitlements')
    say(shlex.join(map(str, signing)))
    say(entitlements.decode().strip())
    run(signing)
    run(['codesign', '--verify', '--strict', BIN / 'openshell-driver-vm'])
    signed = subprocess.run(['codesign', '-d', '--entitlements', ':-', str(BIN / 'openshell-driver-vm')],
                            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout
    if plistlib.loads(signed) != plistlib.loads(entitlements):
        raise ValueError('Signed driver entitlement mismatch')


def prepare_ext_tools(dependencies, env):
    brew = shutil.which('brew')
    if brew:
        keg = Path(run([brew, '--prefix', 'e2fsprogs'], env=env, quiet=True))
        if keg.is_dir():
            say(f'Homebrew e2fsprogs keg {keg.resolve()} is untested and will be skipped.')
    version = dependencies['e2fsprogs']['version']
    name = f'e2fsprogs-{version}.tar.gz'
    archive = DOWNLOADS / name
    say(f'Building project-local e2fsprogs {version} from the verified kernel.org source.')
    download(f'https://mirrors.edge.kernel.org/pub/linux/kernel/people/tytso/e2fsprogs/v{version}/{name}',
             dependencies['e2fsprogs']['sha256'], archive)
    with tempfile.TemporaryDirectory(prefix='build-', dir=SHELL / 'tmp') as build:
        run(['tar', '-xzf', archive, '-C', build], env=env)
        src = Path(build) / f'e2fsprogs-{version}'
        run(['./configure', f'--prefix={SHELL}', f'--sysconfdir={CONFIG}', '--disable-nls',
             '--disable-e2initrd-helper', '--disable-uuidd', 'MKDIR_P=mkdir -p'], cwd=src, env=env, logged=True)
        run(['make', '-j4'], cwd=src, env=env, logged=True)
        for tool, location in EXT_TOOLS.items():
            shutil.copyfile(src / location, BIN / tool)
            (BIN / tool).chmod(0o700)
        shutil.copyfile(src / 'misc/mke2fs.conf', CONFIG / 'mke2fs.conf')


def prepare_image(dependencies, env):
    run([sys.executable, '-m', 'pip', '--isolated', '--disable-pip-version-check', '--no-cache-dir',
         '--cert', CA_BUNDLE, 'download', '--index-url', 'https://pypi.org/simple', '--only-binary=:all:', '--no-deps',
         '--require-hashes', '--dest', STATE / 'vendor', '-r', ROOT / 'cost_model/pdf-requirements.txt'], env=env)
    pinned_pdf_library(ROOT)
    settings = dependencies['base_image']
    register = settings['registry']
    repo = settings['repository']
    digest = settings['manifest']
    if (register, repo, digest) != ('registry-1.docker.io', 'library/python', BASE_DIGEST):
        raise ValueError('Base image pin does not match the rootfs builder')
    say(f'Base image registry: {register}/{repo}@{digest}.')
    prefix = f'https://{register}/v2/{repo}'
    query = urllib.parse.urlencode({'service': 'registry.docker.io', 'scope': f'repository:{repo}:pull'})
    with urllib.request.urlopen('https://auth.docker.io/token?' + query, timeout=30,
                                context=ssl.create_default_context(cafile=CA_BUNDLE)) as response:
        authorization = 'Bearer ' + json.load(response)['token']
    headers = {'Authorization': authorization}
    blobs = OCI / 'blobs/sha256'
    manifest = blobs / digest.removeprefix('sha256:')
    types = 'application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json'
    download(f'{prefix}/manifests/{digest}', manifest.name, manifest, headers=headers | {'Accept': types})
    say(f'Verified image manifest {digest}')
    details = json.loads(manifest.read_bytes())
    for label, descriptor in [('config', details['config']), *(('layer', item) for item in details['layers'])]:
        digest = descriptor['digest']
        if not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
            raise ValueError('Invalid OCI descriptor SHA-256')
        blob = blobs / digest.removeprefix('sha256:')
        download(f'{prefix}/blobs/{digest}', blob.name, blob, headers=headers)
        if blob.stat().st_size != descriptor['size']:
            raise ValueError('OCI descriptor size mismatch')
        say(f'Verified image {label} {digest}')
    # The existing builder verifies the manifest, config and layers again before reading the tar entries.
    staged = ROOTFS.with_name('quoteguard-rootfs-next.tar')
    run([sys.executable, '-B', ROOT / 'scripts/build_rootfs.py', OCI, staged], env=env)
    with tarfile.open(staged, 'r:') as tar:
        for name, body in approved_files(ROOT).items():
            member = tar.getmember('usr/local/lib/quoteguard/' + name)
            if member.mode != 0o444 or tar.extractfile(member).read() != body:
                raise ValueError(f'Unexpected read-only rootfs file: {name}')
    staged.replace(ROOTFS)
    say(f'Rootfs SHA-256: {sha256(ROOTFS)}')


def prepare_tls():
    ca, leaf = TLS / 'ca.crt', TLS / 'ca.key'
    if not ca.exists():
        config = TLS / 'ca.cnf'
        config.write_text('[req]\ndistinguished_name = dn\n[dn]\n[ca]\nbasicConstraints = critical,CA:TRUE\n'
                          'keyUsage = critical,keyCertSign,cRLSign\n')
        run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '365',
             '-subj', '/CN=QuoteGuard Local CA', '-config', config, '-extensions', 'ca',
             '-keyout', leaf, '-out', ca], logged=True)
        for role in ('server', 'client'):
            target = TLS / role
            request = target / 'tls.csr'
            ext = target / 'extensions.cnf'
            usage = 'serverAuth\nsubjectAltName = DNS:localhost,IP:127.0.0.1' if role == 'server' else 'clientAuth'
            ext.write_text(f'basicConstraints = critical,CA:FALSE\nextendedKeyUsage = {usage}\n')
            run(['openssl', 'req', '-new', '-newkey', 'rsa:2048', '-nodes', '-subj', f'/CN=QuoteGuard {role}',
                 '-keyout', target / 'tls.key', '-out', request], logged=True)
            run(['openssl', 'x509', '-req', '-in', request, '-CA', ca, '-CAkey', leaf,
                 '-CAcreateserial', '-days', '365', '-extfile', ext, '-out', target / 'tls.crt'], logged=True)
        jwt = TLS / 'jwt'
        run(['openssl', 'genpkey', '-algorithm', 'Ed25519', '-out', jwt / 'signing.pem'], logged=True)
        run(['openssl', 'pkey', '-in', jwt / 'signing.pem', '-pubout', '-out', jwt / 'public.pem'], logged=True)
        (jwt / 'kid').write_text(secrets.token_hex(16))
    for role, purpose in (('server', 'sslserver'), ('client', 'sslclient')):
        run(['openssl', 'verify', '-purpose', purpose, '-CAfile', ca, TLS / role / 'tls.crt'])
    for name, src in (('ca.crt', ca), ('tls.crt', TLS / 'client/tls.crt'), ('tls.key', TLS / 'client/tls.key')):
        target = REGISTRATION / 'mtls' / name
        shutil.copyfile(src, target)
        target.chmod(0o600)
    write_json(REGISTRATION / 'metadata.json', {'name': 'openshell', 'auth_mode': 'mtls', 'gateway_port': 0,
                                                'gateway_endpoint': f'https://127.0.0.1:{GATEWAY_PORT}', 'is_remote': False})


def openclaw_config():
    # JSON escape path placeholders before interpreting the generated config.
    state = json.dumps(str(STATE), ensure_ascii=False)[1:-1]
    project = json.dumps(str(ROOT), ensure_ascii=False)[1:-1]
    template = (TEMPLATES / 'openclaw.json').read_text()
    return json.loads(template.replace('@STATE@', state).replace('@PROJECT@', project))


def render_configs(dependencies):
    if (STATE / 'openclaw.json').exists():
        raise ValueError('OpenClaw config already exists in this clone. Preserve it and review before rerunning setup.')
    write_json(STATE / 'openclaw.json', openclaw_config())
    image = dependencies['base_image']
    state = json.dumps(str(STATE), ensure_ascii=False)[1:-1]
    base = (TEMPLATES / 'gateway.toml').read_text()
    (CONFIG / 'gateway.toml').write_text(base.replace('@STATE@', state).replace(
        '@IMAGE@', f"docker.io/{image['repository']}@{image['manifest']}"))
    shutil.copyfile(TEMPLATES / 'deny.yaml', CONFIG / 'deny.yaml')


def main():
    os.umask(0o077)
    preflight()
    if (STATE / 'openclaw.json').exists():
        raise ValueError('This setup requires a clone without an existing OpenClaw config')
    prepare_dirs()
    env = configure_local()
    deps = json.loads((TEMPLATES / 'dependencies.json').read_text())
    prepare_npm(env)
    prepare_openshell(deps)
    prepare_ext_tools(deps, env)
    prepare_image(deps, env)
    prepare_tls()
    render_configs(deps)
    run([ROOT / 'quoteclaw', 'config', 'validate'])
    say('Setup ready. Sign in manually with ./quoteclaw models auth login --provider openai --method siwc')
    say('After sign-in, run python3 -B scripts/live.py --runs 1 --demo')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f'QuoteGuard setup stopped: {exc}')
