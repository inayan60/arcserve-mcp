"""Reusable integration entrypoint, independent of MCP and any LLM."""
from .transport import SshWorkerTransport
from .udp import UdpModule
from .backup import BackupModule
from datetime import datetime, timezone


class IntegrationService:
    def __init__(self, transport=None):
        self.transport = transport if transport is not None else SshWorkerTransport()
        self.udp = UdpModule(self.transport)
        self.backup = BackupModule(self.transport)

    def _observe(self, operation, action):
        value = action()
        value['observation'] = {'observed_at': datetime.now(timezone.utc).isoformat(),
                                'source': 'injected_transport', 'instance_id': 'demo',
                                'operation': operation}
        return value

    def udp_nodes_list(self, page_size=10, offset=0):
        return self._observe('udp_nodes_list', lambda: self.udp.nodes_list(page_size, offset))

    def udp_recovery_sources_list(self):
        from .recovery import RecoveryModule
        return self._observe('udp_recovery_sources_list', RecoveryModule(self.transport).sources_list)

    def udp_recovery_points_list(self, source_id, page_size=10, offset=0):
        from .recovery import RecoveryModule
        return self._observe('udp_recovery_points_list',
                             lambda: RecoveryModule(self.transport).points_list(source_id, page_size, offset))

    def backup_jobs_list(self):
        return self._observe('backup_jobs_list', self.backup.jobs_list)

    def backup_tape_sessions_list(self, tape_id):
        from .backup_catalog import BackupCatalogModule
        return self._observe('backup_tape_sessions_list',
                             lambda: BackupCatalogModule(self.transport).tape_sessions_list(tape_id))

    def udp_recovery_items_list(self, source_id, session_id, sub_session_id, parent_id=-1, page_size=10, offset=0):
        from .recovery import RecoveryModule
        return self._observe('udp_recovery_items_list', lambda: RecoveryModule(self.transport).items_list(
            source_id, session_id, sub_session_id, parent_id, page_size, offset))

    def backup_devices_list(self):
        return self._observe('backup_devices_list', self.backup.devices_list)

    def capabilities(self) -> dict:
        state = self.transport.call('capabilities', {})
        available = state.get('outcomeUnknown') is not True
        tape_restore_enabled = state.get('backupTapeRestoreEnabled') is True
        return {
            'mode': 'read_and_approved_restore' if state.get('restoreEnabled') is True or tape_restore_enabled else 'read_only',
            'modules': {
                'udp': {'nodes_list': 'enabled' if available and state.get('udpEnabled') is True else 'blocked',
                        'recovery_items_list': 'enabled' if available and state.get('recoveryCatalogEnabled') is True else 'blocked',
                        'selected_file_restore': 'enabled' if available and state.get('recoverySelectionEnabled') is True else 'blocked',
                        'recovery_points_list': ('blocked' if not available else
                                                 'enabled' if state.get('recoveryBrowseEnabled') is True else
                                                 'contract_unverified'),
                        'restore': 'approved_profiles_only' if available and state.get('restoreEnabled') is True else 'blocked'},
                'backup': {'jobs_list': 'enabled' if available and state.get('backupEnabled') is True and state.get('backupJobsEnabled', True) is True else 'blocked',
                           'devices_list': 'enabled' if available and state.get('backupEnabled') is True else 'blocked',
                           'tape_sessions_list': 'enabled' if available and state.get('backupTapeCatalogEnabled') is True else 'blocked',
                           'restore': 'approved_profiles_only' if available and tape_restore_enabled else 'blocked'},
            },
            'privilege_boundary': 'dedicated_account_and_restricted_ssh_worker',
            'selected_restore_max_bytes': 67108864,
            'selected_restore_objects': ['file'],
            'selected_restore_destination': 'demo-private-files',
            'native_backup_privilege': 'caroot_equivalence',
            'warnings': ['configuration_enablement_not_health_check', 'metadata_does_not_prove_recovery'],
        }

    def udp_restore_profiles_list(self):
        from .restore import call
        return call(self.transport, 'udp_restore_profiles_list', {})

    def udp_restore_submit(self, profile_id, request_id):
        from .restore import call
        return call(self.transport, 'udp_restore_submit', {'profile_id': profile_id, 'request_id': request_id})

    def udp_restore_status(self, request_id):
        from .restore import call
        return call(self.transport, 'udp_restore_status', {'request_id': request_id})

    def backup_tape_restore_submit(self, profile_id, request_id):
        from .restore import TAPE_SUBMIT, call
        return call(self.transport, TAPE_SUBMIT, {'profile_id': profile_id, 'request_id': request_id})

    def backup_tape_restore_status(self, request_id):
        from .restore import TAPE_STATUS, call
        return call(self.transport, TAPE_STATUS, {'request_id': request_id})

    def udp_restore_selection_submit(self, source_id, session_id, sub_session_id, parent_id, item_id,
                                     request_id, destination_id='demo-private-files', offset=0):
        from .restore import call
        return call(self.transport, 'udp_restore_selection_submit', dict(source_id=source_id,
            session_id=session_id, sub_session_id=sub_session_id, parent_id=parent_id, item_id=item_id,
            request_id=request_id, destination_id=destination_id, offset=offset))
