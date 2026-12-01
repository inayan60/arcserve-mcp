"""Explicitly synthetic metadata transport. No network or process execution."""
from .transport import IntegrationError


class DemoTransport:
    def call(self, operation, params=None):
        params = params or {}
        if operation == 'capabilities':
            return {'udpEnabled': True, 'backupEnabled': True, 'readOnly': True}
        if operation == 'udp_nodes_list':
            offset = params.get('offset', 0)
            return {'nodes': [] if offset else [{'id': 'demo-001', 'hostname': 'backup.example.invalid'}],
                    'next_offset': None, 'complete': True, 'reportedTotalCount': '1', 'warnings': []}
        if operation == 'backup_jobs_list':
            return {'jobs': [], 'complete': True, 'warnings': []}
        if operation == 'backup_devices_list':
            return {'raw_catalog_text': [], 'complete': True, 'warnings': []}
        raise IntegrationError('disabled')
