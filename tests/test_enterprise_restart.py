"""Exercise restart failure recovery using temporary scripts; never calls Docker."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1] / 'odoo16E/restart_odoo16e.sh'


class RestartTests(unittest.TestCase):
    def run_script(self, upgrade_status=0, start_status=0, health_status=0):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = SOURCE.read_text().replace('BASE_DIR="/home/odoo/odoo16/odoo16E"', f'BASE_DIR="{root}"')
            start = source.index('ensure_db_and_image() {')
            end = source.index('while [[ $# -gt 0 ]]', start)
            source = source[:start] + 'ensure_db_and_image() { return 0; }\n\n' + source[end:]
            (root / 'restart.sh').write_text(source)
            scripts = {
                'stop_odoo16e.sh': 'echo stop >> "$TEST_EVENTS"\n',
                'start_odoo16e.sh': f'echo start >> "$TEST_EVENTS"\nexit {start_status}\n',
                'docker': f'if [[ "$1" == run ]]; then echo upgrade >> "$TEST_EVENTS"; exit {upgrade_status}; fi\n',
                'curl': f'exit {health_status}\n',
            }
            for name, body in scripts.items():
                path = root / name
                path.write_text('#!/bin/bash\n' + body)
                path.chmod(0o755)
            env = dict(os.environ, PATH=str(root) + ':' + os.environ['PATH'], TEST_EVENTS=str(root / 'events'))
            result = subprocess.run(['bash', str(root / 'restart.sh'), '--upgrade', 'dtsc', '--wait', '1'],
                                    env=env, capture_output=True, text=True, timeout=10)
            return result, (root / 'events').read_text().splitlines()

    def test_success(self):
        result, events = self.run_script()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(events, ['stop', 'upgrade', 'start'])
        self.assertIn('Restart completed.', result.stdout)

    def test_upgrade_failure_recovers_and_preserves_status(self):
        result, events = self.run_script(upgrade_status=42)
        self.assertEqual(result.returncode, 42)
        self.assertEqual(events, ['stop', 'upgrade', 'start'])
        self.assertIn('Services recovered.', result.stderr)
        self.assertNotIn('Restart completed.', result.stdout)

    def test_failed_recovery_is_not_reported_as_success(self):
        result, events = self.run_script(upgrade_status=42, start_status=7)
        self.assertEqual(result.returncode, 42)
        self.assertEqual(events.count('start'), 1)
        self.assertIn('Service recovery could not start.', result.stderr)

    def test_failed_health_check_is_not_reported_as_recovered(self):
        result, _ = self.run_script(upgrade_status=42, health_status=1)
        self.assertEqual(result.returncode, 42)
        self.assertIn('Recovery health checks failed.', result.stderr)

    def test_start_failure_retries_once(self):
        result, events = self.run_script(start_status=7)
        self.assertEqual(result.returncode, 7)
        self.assertEqual(events.count('start'), 2)


if __name__ == '__main__':
    unittest.main()
