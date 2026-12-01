"""Restricted SSH transport. No shell credentials or arbitrary commands."""
import subprocess
import threading
import json


class IntegrationError(RuntimeError):
    """Safe, typed error; messages must not contain remote stdout or secrets."""
    def __init__(self, code: str, message: str = 'Arcserve request could not be completed'):
        super().__init__(message)
        self.code = code


class SshWorkerTransport:
    OPERATIONS = frozenset({'capabilities', 'udp_nodes_list', 'backup_jobs_list', 'backup_devices_list',
                            'udp_restore_profiles_list', 'udp_restore_submit', 'udp_restore_status',
                            'udp_recovery_sources_list', 'udp_recovery_points_list', 'udp_recovery_items_list',
                            'udp_restore_selection_submit', 'backup_tape_sessions_list',
                            'backup.tape_restore.submit', 'backup.tape_restore.status'})

    def __init__(self, *, runner=None, identity_file='/run/secrets/worker_key',
                 known_hosts_file='/run/secrets/known_hosts', ssh_executable='ssh'):
        # Publication scope: only dependency-injected offline runners are supported.
        # No subprocess fallback: backend workers and deployment are intentionally excluded.
        self._runner = runner
        self._identity_file = str(identity_file)
        self._known_hosts_file = str(known_hosts_file)
        self._ssh_executable = ssh_executable
        self._lock = threading.Lock()

    def call(self, operation: str, params: dict | None = None) -> dict:
        if operation not in self.OPERATIONS:
            raise IntegrationError('operation_not_allowed')
        params = {} if params is None else params
        from .restore import OPERATIONS, validate
        if operation in OPERATIONS:
            validate(operation, params)
        from .recovery import OPERATIONS as RECOVERY_OPERATIONS, validate as validate_recovery
        if operation in RECOVERY_OPERATIONS:
            validate_recovery(operation, params)
        if operation == 'backup_tape_sessions_list':
            from .backup_catalog import validate as validate_backup_catalog
            validate_backup_catalog(operation, params)
        allowed = ({'profile_id', 'request_id'} if operation in {'udp_restore_submit', 'backup.tape_restore.submit'} else
                   {'source_id', 'session_id', 'sub_session_id', 'parent_id', 'item_id', 'request_id', 'destination_id', 'offset'} if operation == 'udp_restore_selection_submit' else
                   {'request_id'} if operation in {'udp_restore_status', 'backup.tape_restore.status'} else
                   {'source_id', 'page_size', 'offset'} if operation == 'udp_recovery_points_list' else
                   {'source_id', 'session_id', 'sub_session_id', 'parent_id', 'page_size', 'offset'} if operation == 'udp_recovery_items_list' else
                   {'tape_id'} if operation == 'backup_tape_sessions_list' else
                   {'page_size', 'offset'} if operation == 'udp_nodes_list' else set())
        if type(params) is not dict or set(params) - allowed:
            raise IntegrationError('invalid_request')
        if operation == 'udp_nodes_list':
            size, offset = params.get('page_size', 10), params.get('offset', 0)
            if type(size) is not int or not 1 <= size <= 100 or type(offset) is not int or not 0 <= offset <= 1_000_000:
                raise IntegrationError('invalid_request')
        if self._runner is None:
            raise IntegrationError('not_configured')
        if not self._lock.acquire(blocking=False):
            raise IntegrationError('busy')
        command = [self._ssh_executable, '-F', '/dev/null', '-i', self._identity_file,
                   '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
                   '-o', 'StrictHostKeyChecking=yes', '-o', 'ConnectTimeout=10',
                   '-o', 'HostKeyAlias=backup.example.invalid',
                   '-o', 'UserKnownHostsFile=' + self._known_hosts_file,
                   'demo_reader@backup.example.invalid', 'arcserve-mcp']
        try:
            result = self._runner(command, input=json.dumps({'operation': operation, 'params': params}).encode('utf-8'),
                                  capture_output=True, timeout=140, shell=False)
            if result.returncode not in (0, 1) or not result.stdout:
                raise IntegrationError('transport_error')
            if len(result.stdout) > 2 * 1024 * 1024:
                raise IntegrationError('output_limit')
            response = json.loads(result.stdout.decode('utf-8-sig'))
            if type(response) is not dict or type(response.get('ok')) is not bool:
                raise IntegrationError('parse_error')
            if not response['ok']:
                error = response.get('error', {})
                code = error.get('code') if isinstance(error, dict) else None
                permitted_codes = {'blocked', 'disabled', 'not_configured', 'contract_unverified', 'command_denied',
                                   'busy', 'invalid_request', 'operation_not_allowed', 'authentication_failed',
                                   'permission_denied', 'native_error', 'soap_fault', 'tls_validation_failed',
                                   'outcome_unknown', 'timeout', 'parse_error', 'output_limit', 'internal_error'}
                raise IntegrationError(code if code in permitted_codes else 'worker_error')
            if result.returncode != 0 or type(response.get('data')) is not dict:
                raise IntegrationError('parse_error')
            return response['data']
        except subprocess.TimeoutExpired:
            raise IntegrationError('outcome_unknown') from None
        except OSError:
            raise IntegrationError('transport_error') from None
        except (UnicodeError, ValueError, KeyError, TypeError):
            raise IntegrationError('parse_error') from None
        finally:
            self._lock.release()
