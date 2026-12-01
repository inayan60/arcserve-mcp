"""Default-off boundaries and genuine synthetic MCP service behavior."""
import unittest
from unittest.mock import patch
from arcserve_mcp.transport import SshWorkerTransport, IntegrationError
from arcserve_mcp.service import IntegrationService
from arcserve_mcp.demo import DemoTransport


class PublicationTest(unittest.TestCase):
    def test_default_transport_never_launches_ssh(self):
        with patch('subprocess.run', side_effect=AssertionError('must not execute')):
            with self.assertRaises(IntegrationError) as error:
                SshWorkerTransport().call('capabilities')
        self.assertEqual(error.exception.code, 'not_configured')

    def test_demo_has_synthetic_metadata_and_refuses_restore(self):
        service = IntegrationService(DemoTransport())
        self.assertEqual(service.capabilities()['mode'], 'read_only')
        self.assertEqual(service.udp_nodes_list()['nodes'][0]['hostname'], 'backup.example.invalid')
        self.assertEqual(service.udp_nodes_list(offset=1)['nodes'], [])
        self.assertEqual(service.backup_jobs_list()['jobs'], [])
        with self.assertRaises(IntegrationError) as error:
            service.udp_restore_submit('dummy-profile', '12345678-1234-4234-8234-123456789abc')
        self.assertEqual(error.exception.code, 'disabled')
