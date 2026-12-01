"""Strict approved-profile restore boundary; no caller-selected paths or hosts."""
import re
from uuid import UUID
from .contracts import project, warnings
from .transport import IntegrationError

TAPE_SUBMIT = 'backup.tape_restore.submit'
TAPE_STATUS = 'backup.tape_restore.status'
TAPE_OPERATIONS = frozenset({TAPE_SUBMIT, TAPE_STATUS})
OPERATIONS = {'udp_restore_profiles_list', 'udp_restore_submit', 'udp_restore_status',
              'udp_restore_selection_submit'} | TAPE_OPERATIONS
PROFILE_PATTERN = r'[a-z0-9][a-z0-9-]{0,63}'
STATES = frozenset({'outcome_unknown', 'submitted', 'running', 'finished', 'canceled', 'failed', 'incomplete'})
TAPE_REQUIRED = frozenset({'request_id', 'profile_id', 'state', 'job_number', 'verified',
                           'bytes_read', 'sha256'})
TAPE_FIELDS = TAPE_REQUIRED | {'tape_verified', 'tape_id', 'tape_serial', 'session_number'}
FIELDS = frozenset({'request_id', 'profile_id', 'state', 'destination', 'job_id',
                    'job_status', 'session_id', 'sub_session_id', 'recovery_point_time',
                    'source_host', 'source_file', 'destination_root', 'bytes', 'sha256',
                    'shortcut_structure', 'verified', 'data_only', 'source_id', 'destination_id',
                    'parent_id', 'item_id', 'expected_bytes'})

def validate(operation, params):
    if operation == 'udp_restore_selection_submit':
        allowed = {'source_id', 'session_id', 'sub_session_id', 'parent_id', 'item_id',
                   'request_id', 'destination_id', 'offset'}
        if type(params) is not dict or set(params) - allowed or not allowed - {'destination_id', 'offset'} <= set(params):
            raise IntegrationError('invalid_request')
        from .recovery import validate as validate_recovery
        validate_recovery('udp_recovery_items_list', {key: value for key, value in params.items()
                          if key in {'source_id', 'session_id', 'sub_session_id', 'parent_id', 'offset'}})
        if (type(params['item_id']) is not int or not 0 <= params['item_id'] < 2**63 or
                type(params.get('destination_id', 'demo-private-files')) is not str or
                params.get('destination_id', 'demo-private-files') != 'demo-private-files'):
            raise IntegrationError('invalid_request')
        return validate('udp_restore_status', {'request_id': params['request_id']})
    allowed = ({'profile_id', 'request_id'} if operation in {'udp_restore_submit', TAPE_SUBMIT} else
               {'request_id'} if operation in {'udp_restore_status', TAPE_STATUS} else set())
    if type(params) is not dict or set(params) != allowed:
        raise IntegrationError('invalid_request')
    if 'request_id' in allowed:
        value = params['request_id']
        try:
            if type(value) is not str or str(UUID(value)) != value:
                raise ValueError()
        except (ValueError, AttributeError):
            raise IntegrationError('invalid_request') from None
    if 'profile_id' in allowed and (type(params['profile_id']) is not str or
            not re.fullmatch(PROFILE_PATTERN, params['profile_id'])):
        raise IntegrationError('invalid_request')

def call(transport, operation, params):
    validate(operation, params)
    value = transport.call(operation, params)
    if operation in TAPE_OPERATIONS:
        return _project_tape_restore(value, params)
    if operation == 'udp_restore_profiles_list':
        rows = value.get('profiles')
        if type(rows) is not list or len(rows) > 1 or any(type(r) is not dict for r in rows):
            raise IntegrationError('parse_error')
        return {'profiles': [project(row, FIELDS) for row in rows]}
    result = project(value, FIELDS)
    result['warnings'] = warnings(value)
    if result.get('request_id') != params['request_id'] or result.get('state') not in STATES:
        raise IntegrationError('parse_error')
    return result


def _project_tape_restore(value, params):
    if type(value) is not dict or not TAPE_REQUIRED <= value.keys():
        raise IntegrationError('parse_error')
    result = project(value, TAPE_FIELDS)
    profile = result['profile_id']
    if (result['request_id'] != params['request_id'] or type(profile) is not str
            or not re.fullmatch(PROFILE_PATTERN, profile) or params.get('profile_id', profile) != profile
            or result['state'] not in STATES or type(result['verified']) is not bool
            or type(result.get('tape_verified', False)) is not bool):
        raise IntegrationError('parse_error')
    for key, minimum in (('job_number', 1), ('session_number', 1), ('bytes_read', 0)):
        number = result.get(key)
        if number is not None and (type(number) is not int or number < minimum):
            raise IntegrationError('parse_error')
    for key, pattern in (('sha256', r'[0-9a-fA-F]{64}'),
                         ('tape_id', r'[A-Fa-f0-9]{1,16}(?::[0-9]{1,10})?'),
                         ('tape_serial', r'[A-Za-z0-9_-]{1,64}')):
        text = result.get(key)
        if text is not None and (type(text) is not str or not re.fullmatch(pattern, text)):
            raise IntegrationError('parse_error')
    if result['job_number'] is None and result['state'] in {'submitted', 'running', 'finished'}:
        raise IntegrationError('parse_error')
    if result['verified'] and (result['state'] != 'finished' or result['bytes_read'] is None
                               or result['sha256'] is None):
        raise IntegrationError('parse_error')
    # Catalog identity or recovered bytes alone do not prove a physical tape read.
    result['tape_verified'] = (result.get('tape_verified') is True and result['job_number'] is not None
                               and all(result.get(key) is not None for key in
                                       ('tape_id', 'tape_serial', 'session_number')))
    result['verified'] = result['verified'] and result['tape_verified']
    result['warnings'] = warnings(value)
    return result
