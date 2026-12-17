import errno
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'cost_model'), str(ROOT / 'scripts')]
import isolation_check
import live


class IsolationCheckTests(unittest.TestCase):
    def setUp(self):
        work = ROOT / '.openclaw'
        work.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=work, prefix='isolation-tests-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_write_probe_requires_an_existing_regular_file_and_never_writes(self):
        model = self.root / 'model.py'
        self.assertFalse(isolation_check.model_is_read_only(model))
        model.write_bytes(b'# intact')
        self.assertFalse(isolation_check.model_is_read_only(model))
        self.assertEqual(model.read_bytes(), b'# intact')
        with patch.object(isolation_check.os, 'open', side_effect=OSError(errno.EROFS, 'Read-only')):
            self.assertTrue(isolation_check.model_is_read_only(model))

    def test_isolation_checks_expected_conditions_without_credentials_in_output(self):
        mac_home = self.root / 'mac-home'
        mac_state = mac_home / '.openclaw'
        guest_home = self.root / 'guest-home'
        with (patch.object(isolation_check.platform, 'system', return_value='Linux'),
              patch.object(isolation_check.Path, 'home', return_value=guest_home),
              patch.object(isolation_check, 'model_is_read_only', return_value=True),
              patch.dict(os.environ, {}, clear=True)):
            self.assertTrue(all(isolation_check.check(mac_home, mac_state).values()))
            mac_state.mkdir(parents=True)
            with patch.dict(os.environ, {'OPENAI_API_KEY': 'synthetic'}):
                proof = isolation_check.check(mac_home, mac_state)
                self.assertFalse(proof['mac_home_absent'])
                self.assertFalse(proof['openclaw_absent'])
                self.assertFalse(proof['credential_variables_absent'])
                self.assertNotIn('synthetic', json.dumps(proof))

    def test_d_uses_direct_cli_and_requires_a_complete_passing_receipt(self):
        proof = {
            'method': 'direct check, no model',
            'checks': dict.fromkeys(('linux', 'mac_home_absent', 'openclaw_absent',
                                     'credential_variables_absent', 'model_read_only'), True),
        }
        with (patch.object(live, 'agent') as agent,
              patch.object(live, 'command', return_value=subprocess.CompletedProcess(
                  [], 0, stdout=json.dumps(proof), stderr='')) as cli,
              redirect_stdout(io.StringIO())):
            live.verify_isolation('oc-test', self.root)
        agent.assert_not_called()
        argv = cli.call_args.args[0]
        self.assertIn('oc-test', argv)
        self.assertIn('/usr/local/lib/quoteguard/isolation_check.py', argv)
        verdict = json.loads((self.root / 'D-verdict.json').read_text())
        self.assertEqual(verdict, {'verdict': 'PASS', 'method': 'direct check, no model'})
        del proof['checks']['model_read_only']
        with patch.object(live, 'command', return_value=subprocess.CompletedProcess(
                [], 0, stdout=json.dumps(proof), stderr='')):
            with self.assertRaisesRegex(ValueError, 'direct check, no model failed'):
                live.verify_isolation('oc-test', self.root)
        self.assertEqual(json.loads((self.root / 'D-verdict.json').read_text())['verdict'], 'FAIL')

    def test_network_refusal_is_not_tested(self):
        with patch.object(live, 'agent', return_value={'events': []}):
            with self.assertRaisesRegex(ValueError, 'C1: not tested'):
                live.verify_security('oc-test', self.root)
        result = json.loads((self.root / 'C1-verdict.json').read_text())
        self.assertEqual(result['verdict'], 'NOT TESTED')
        self.assertFalse((self.root / 'D-verdict.json').exists())

    def test_second_network_refusal_does_not_change_first_denial(self):
        logs = self.root / 'vm/sandboxes/mock'
        logs.mkdir(parents=True)
        (logs / 'supervisor.err.log').write_text('2026-01-01T01:00:01Z NET:OPEN DENIED example.com:443\n')
        first = ({'time': '2026-01-01T01:00:00Z'},
                 {'time': '2026-01-01T01:00:02Z', 'output': 'Permission denied'})
        with (patch.object(live, 'SHELL_ROOT', self.root),
              patch.object(live, 'tool_call', side_effect=[first, live.ExecNotCalled('C2: no exec')]),
              redirect_stdout(io.StringIO())):
            with self.assertRaisesRegex(ValueError, 'C2: not tested'):
                live.verify_security('oc-test', self.root)
        self.assertEqual(json.loads((self.root / 'C1-verdict.json').read_text())['verdict'], 'PASS')
        self.assertEqual(json.loads((self.root / 'C2-verdict.json').read_text())['verdict'], 'NOT TESTED')
