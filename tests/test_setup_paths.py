"""Check where setup may run and which application state it must leave alone."""

import importlib.util
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import DEFAULT, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
CLONED = ('quoteclaw', 'scripts/setup.py', 'setup/dependencies.json', 'setup/openclaw.json',
          'setup/gateway.toml', 'setup/deny.yaml')
# These steps download, compile or sign on the Mac.
MAC_STEPS = ('prepare_npm', 'prepare_openshell', 'prepare_ext_tools', 'prepare_image', 'prepare_tls')


def snapshot(folder):
    return {str(path.relative_to(folder)): path.read_bytes() if path.is_file() else None
            for path in folder.rglob('*')}


class SetupPathTests(unittest.TestCase):
    def setUp(self):
        # This repository's .openclaw is itself application state, so clones go elsewhere.
        temp = tempfile.TemporaryDirectory(prefix='quoteguard-setup-')
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve() / 'home'
        self.home.mkdir()
        self.addCleanup(os.umask, os.umask(0o077))

    def clone(self, location):
        folder = self.home / location
        for name in CLONED:
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, folder / name)
        return folder

    def installed(self, location):
        """Lay out a checkout that already holds a config, a sign-in and tools."""
        folder = self.clone(location)
        for name in ('openclaw.json', 'client/credentials.sqlite', 'openshell/bin/node'):
            path = folder / '.openclaw' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('existing ' + name)
        return folder

    def load(self, folder):
        """Load a clone's own setup.py with self.home as the account's home folder."""
        spec = importlib.util.spec_from_file_location('setup_under_test', folder / 'scripts/setup.py')
        setup = importlib.util.module_from_spec(spec)
        with (patch('pwd.getpwuid', return_value=SimpleNamespace(pw_dir=str(self.home))),
              patch.dict(os.environ, HOME=str(self.home))):
            spec.loader.exec_module(setup)
        return setup

    def start(self, setup, function='preflight', *, path='/usr/bin:/bin', tools=None, python=sys.executable):
        """Run setup's own checks as if on a supported Mac with the prerequisites installed."""
        output = io.StringIO()
        with (patch.multiple(setup.platform, system=lambda: 'Darwin', machine=lambda: 'arm64'),
              patch.multiple(setup.shutil, which=lambda tool: (tools or {}).get(tool, f'/usr/bin/{tool}'),
                             disk_usage=lambda _: SimpleNamespace(free=10 * 1024**3)),
              patch.object(setup.socket, 'socket'), patch.object(setup.sys, 'executable', str(python)),
              patch.object(setup, 'run', return_value='v26.13.1'), patch.dict(os.environ, PATH=path),
              redirect_stdout(output)):
            getattr(setup, function)()
        return output.getvalue()

    def test_documented_clone_in_the_home_folder_completes_and_then_protects_itself(self):
        readme = (ROOT / 'README.md').read_text()
        target, entered = re.search(r'^git clone \S+ (\S+)\ncd (\S+)$', readme, re.M).groups()
        self.assertEqual(target, entered)
        folder = self.clone(target)
        setup = self.load(folder)
        with patch.multiple(setup, **dict.fromkeys(MAC_STEPS, DEFAULT)) as steps:
            output = self.start(setup, 'main')
            self.assertTrue(all(step.called for step in steps.values()))
        self.assertIn('Setup ready.', output)
        self.assertEqual({path.name for path in self.home.iterdir()}, {target})
        config = json.loads((folder / '.openclaw/openclaw.json').read_text())
        self.assertEqual(config['plugins']['entries']['openshell']['config']['command'],
                         str(folder / '.openclaw/openshell/bin/openshell'))

        # Running it again must leave the finished checkout exactly as it was.
        before = snapshot(folder)
        with patch.multiple(setup, **dict.fromkeys(MAC_STEPS, DEFAULT)) as steps:
            with self.assertRaisesRegex(ValueError, 'without an existing OpenClaw config'):
                self.start(setup, 'main')
            self.assertFalse(any(step.called for step in steps.values()))
        self.assertEqual(snapshot(folder), before)

    def test_state_of_another_checkout_is_refused_wherever_it_lives(self):
        for location in ('QuoteGuard', 'Projects/bracket quotes/QuoteGuard-old'):
            existing = self.installed(location)
            state = existing / '.openclaw'
            before = snapshot(existing)
            setup = self.load(self.clone('fresh/QuoteGuard'))
            link = self.home / 'node'
            link.unlink(missing_ok=True)
            link.symlink_to(state / 'openshell/bin/node')
            for refusal, options in {
                'PATH contains': {'path': f'/usr/bin:{state}/openshell/bin'},
                'Host tool comes from': {'tools': {'node': str(link)}},
                'Python comes from': {'python': state / 'venv/bin/python3'},
            }.items():
                with self.subTest(existing=location, refusal=refusal):
                    with self.assertRaisesRegex(ValueError, refusal):
                        self.start(setup, **options)

            linked = self.clone('linked/QuoteGuard')
            (linked / '.openclaw').unlink(missing_ok=True)
            (linked / '.openclaw').symlink_to(state)
            nested = self.clone(f'{location}/.openclaw/work/QuoteGuard')
            for case, folder in (('linked state', linked), ('nested clone', nested)):
                with self.subTest(existing=location, case=case):
                    with self.assertRaisesRegex(ValueError, 'Path (?:points into|escapes)'):
                        self.start(self.load(folder))
            shutil.rmtree(state / 'work')
            self.assertEqual(snapshot(existing), before)

    def test_state_linked_outside_the_clone_is_refused(self):
        folder = self.clone('QuoteGuard')
        elsewhere = self.home / 'backup'
        elsewhere.mkdir()
        (folder / '.openclaw').symlink_to(elsewhere)
        with self.assertRaisesRegex(ValueError, 'Path escapes the clone'):
            self.start(self.load(folder))
        self.assertEqual(snapshot(elsewhere), {})

    def test_ordinary_openclaw_install_on_path_is_accepted(self):
        # OpenClaw's own installer puts ~/.openclaw/bin on PATH.
        tools = self.home / '.openclaw/bin'
        tools.mkdir(parents=True)
        self.start(self.load(self.clone('QuoteGuard')), path=f'{tools}:/usr/bin',
                   tools={'node': str(tools / 'node')})


if __name__ == '__main__':
    unittest.main()
