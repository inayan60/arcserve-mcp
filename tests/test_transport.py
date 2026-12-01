"""Synthetic transport boundary tests; never connects to backup systems."""
import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock


class WorkerTransportTest(unittest.TestCase):
    def test_unknown_operation_is_rejected_before_execution(self):
        import arcserve_mcp
        self.assertTrue((Path(arcserve_mcp.__file__).parent / 'transport.py').exists(), 'restricted transport missing')
        from arcserve_mcp.transport import SshWorkerTransport, IntegrationError
        runner = Mock()
        transport = SshWorkerTransport(runner=runner)
        with self.assertRaises(IntegrationError):
            transport.call('run_command', {'command': 'whoami'})
        runner.assert_not_called()

    def test_known_operation_uses_only_fixed_command_and_stdin_json(self):
        from arcserve_mcp.transport import SshWorkerTransport
        runner = Mock(return_value=subprocess.CompletedProcess([], 0, b'{"ok":true,"data":{"rows":[]}}', b''))
        transport = SshWorkerTransport(runner=runner)
        self.assertEqual(transport.call('backup_jobs_list', {}), {'rows': []})
        args, kwargs = runner.call_args
        self.assertEqual(args[0][-2:], ['demo_reader@backup.example.invalid', 'arcserve-mcp'])
        self.assertIn('StrictHostKeyChecking=yes', args[0])
        self.assertIn('IdentitiesOnly=yes', args[0])
        self.assertEqual(json.loads(kwargs['input']), {'operation': 'backup_jobs_list', 'params': {}})
        self.assertFalse(kwargs['shell'])

    def test_invalid_parameters_never_reach_ssh(self):
        from arcserve_mcp.transport import SshWorkerTransport, IntegrationError
        runner = Mock(return_value=subprocess.CompletedProcess([], 0, b'{"ok":true,"data":{}}', b''))
        transport = SshWorkerTransport(runner=runner)
        for operation, params in [('backup_jobs_list', {'host': 'other'}),
                                  ('udp_nodes_list', {'page_size': True}),
                                  ('udp_nodes_list', {'page_size': 101}),
                                  ('udp_nodes_list', {'offset': '0; whoami'}),
                                  ('udp_nodes_list', {'offset': -1}),
                                  ('udp_nodes_list', {'extra': 'value'})]:
            with self.subTest(operation=operation, params=params):
                with self.assertRaises(IntegrationError):
                    transport.call(operation, params)
        runner.assert_not_called()

    def test_worker_failure_and_timeout_are_typed_without_sensitive_text(self):
        from arcserve_mcp.transport import SshWorkerTransport, IntegrationError
        runner = Mock(return_value=subprocess.CompletedProcess([], 1, b'{"ok":false,"error":{"code":"blocked","message":"synthetic-private-value"}}', b''))
        transport = SshWorkerTransport(runner=runner)
        with self.assertRaises(IntegrationError) as caught:
            transport.call('backup_jobs_list')
        self.assertEqual(caught.exception.code, 'blocked')
        self.assertNotIn('synthetic-private-value', str(caught.exception))
        runner.side_effect = subprocess.TimeoutExpired('ssh', 140)
        with self.assertRaises(IntegrationError) as caught:
            transport.call('backup_jobs_list')
        self.assertEqual(caught.exception.code, 'outcome_unknown')

    def test_shared_host_budget_rejects_concurrent_call(self):
        from arcserve_mcp.transport import SshWorkerTransport, IntegrationError
        runner = Mock(return_value=subprocess.CompletedProcess([], 0, b'{"ok":true,"data":{}}', b''))
        transport = SshWorkerTransport(runner=runner)
        transport._lock.acquire()
        try:
            with self.assertRaises(IntegrationError) as caught:
                transport.call('backup_jobs_list')
            self.assertEqual(caught.exception.code, 'busy')
            runner.assert_not_called()
        finally:
            transport._lock.release()


if __name__ == '__main__':
    unittest.main()
