"""Synthetic service fixtures; no live backups, accounts, or credentials."""
from pathlib import Path
import unittest


class SyntheticWorker:
    def __init__(self):
        self.calls = []
    def call(self, operation, params=None):
        self.calls.append((operation, params or {}))
        if operation == 'capabilities':
            return {'udpEnabled': False, 'backupEnabled': True, 'readOnly': True}
        if operation == 'udp_nodes_list':
            return {'nodes': [{'id': '001', 'vmName': 'synthetic-vm', 'password': 'SYNTHETIC-SECRET'}],
                    'next_offset': 10, 'complete': False, 'reportedTotalCount': '10', 'warnings': []}
        if operation == 'backup_jobs_list':
            return {'jobs': [{'job_number': '9', 'job_id': '00123', 'status': 'ACTIVE', 'owner': 'SYNTHETIC-SECRET'}],
                    'complete': True, 'warnings': []}
        return {'raw_catalog_text': ['Adapter 1', 'password=SYNTHETIC-SECRET'], 'complete': True, 'warnings': []}


class ServiceTest(unittest.TestCase):
    def test_capabilities_distinguish_enabled_from_verified_health(self):
        import arcserve_mcp
        self.assertTrue((Path(arcserve_mcp.__file__).parent / 'service.py').exists(), 'integration service missing')
        from arcserve_mcp.service import IntegrationService
        worker = SyntheticWorker()
        result = IntegrationService(transport=worker).capabilities()
        self.assertEqual(result['modules']['udp']['nodes_list'], 'blocked')
        self.assertEqual(result['modules']['backup']['jobs_list'], 'enabled')
        self.assertIn('configuration_enablement_not_health_check', result['warnings'])
        self.assertEqual(worker.calls, [('capabilities', {})])

    def test_udp_page_is_allowlisted_and_never_promotes_page_count_to_total(self):
        from arcserve_mcp.service import IntegrationService
        worker = SyntheticWorker()
        service = IntegrationService(transport=worker)
        self.assertTrue(callable(getattr(service, 'udp_nodes_list', None)), 'UDP service missing')
        result = service.udp_nodes_list(page_size=10, offset=0)
        self.assertEqual(result['nodes'], [{'id': '001', 'vmName': 'synthetic-vm'}])
        self.assertIsNone(result['total'])
        self.assertEqual(result['reported_total_count'], '10')
        self.assertEqual(result['next_offset'], 10)
        self.assertFalse(result['complete'])
        self.assertNotIn('SYNTHETIC-SECRET', str(result))
        self.assertEqual(worker.calls, [('udp_nodes_list', {'page_size': 10, 'offset': 0})])

    def test_backup_services_do_not_expose_owner_or_sensitive_catalog_lines(self):
        from arcserve_mcp.service import IntegrationService
        service = IntegrationService(transport=SyntheticWorker())
        self.assertTrue(callable(getattr(service, 'backup_jobs_list', None)), 'Backup service missing')
        jobs = service.backup_jobs_list()
        self.assertEqual(jobs['jobs'], [{'job_number': '9', 'job_id': '00123', 'status': 'ACTIVE'}])
        devices = service.backup_devices_list()
        self.assertEqual(devices['observations'], ['Adapter 1'])
        self.assertFalse(devices['complete'])
        self.assertNotIn('SYNTHETIC-SECRET', str(jobs) + str(devices))


if __name__ == '__main__':
    unittest.main()
