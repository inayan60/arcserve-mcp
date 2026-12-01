"""Bounded read-only recovery discovery through the restricted worker."""
import re
from .contracts import project, warnings
from .transport import IntegrationError

OPERATIONS = frozenset({'udp_recovery_sources_list', 'udp_recovery_points_list', 'udp_recovery_items_list'})
SOURCE_PATTERN = r'[a-z0-9][a-z0-9-]{0,63}'
SOURCE_FIELDS = frozenset({'source_id', 'source_host', 'volume', 'destination_id'})


def validate(operation, params):
    """Shared closed contract for service and process boundaries."""
    allowed = {'source_id', 'page_size', 'offset'} if operation in {'udp_recovery_points_list', 'udp_recovery_items_list'} else set()
    if operation == 'udp_recovery_items_list':
        allowed |= {'session_id', 'sub_session_id', 'parent_id'}
    if operation not in OPERATIONS or type(params) is not dict or set(params) - allowed:
        raise IntegrationError('invalid_request')
    if operation in {'udp_recovery_points_list', 'udp_recovery_items_list'}:
        source_id = params.get('source_id')
        size, offset = params.get('page_size', 10), params.get('offset', 0)
        if (type(source_id) is not str or re.fullmatch(SOURCE_PATTERN, source_id) is None or
                type(size) is not int or not 1 <= size <= 100 or
                type(offset) is not int or not 0 <= offset <= 1_000_000):
            raise IntegrationError('invalid_request')
    if operation == 'udp_recovery_items_list':
        for key, minimum, maximum, default in [('session_id', 1, 2**31-1, None),
                ('sub_session_id', 1, 2**31-1, None), ('parent_id', -1, 2**63-1, -1)]:
            value = params.get(key, default)
            if type(value) is not int or not minimum <= value <= maximum:
                raise IntegrationError('invalid_request')


def _object(value, required, nested=()):
    if type(value) is not dict or not set(required) <= set(value):
        raise IntegrationError('parse_error')
    # Drop unknown scalars, reject unexpected nested secret-bearing objects.
    if any(type(item) in (dict, list, tuple) and key not in nested for key, item in value.items()):
        raise IntegrationError('parse_error')
    return value


def _text(value):
    if type(value) is not str or not value or len(value) > 2048 or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise IntegrationError('parse_error')


def _integer(value, minimum=0):
    if type(value) is not int or not minimum <= value < 2**63:
        raise IntegrationError('parse_error')


def _rows(value, maximum):
    if type(value) is not list or len(value) > maximum:
        raise IntegrationError('parse_error')
    return value

class RecoveryModule:
    def __init__(self, transport):
        self.transport = transport

    def items_list(self, source_id, session_id, sub_session_id, parent_id=-1, page_size=10, offset=0):
        params = dict(source_id=source_id, session_id=session_id, sub_session_id=sub_session_id,
                      parent_id=parent_id, page_size=page_size, offset=offset)
        validate('udp_recovery_items_list', params)
        identity = {'source_id', 'session_id', 'sub_session_id', 'parent_id'}
        result = _object(self.transport.call('udp_recovery_items_list', params),
                         identity | {'items', 'total', 'next_offset', 'complete', 'warnings'}, {'items', 'warnings'})
        if any(type(result[key]) is not type(params[key]) or result[key] != params[key] for key in identity):
            raise IntegrationError('parse_error')
        _integer(result['total'])
        rows = _rows(result['items'], page_size)
        expected_count = min(page_size, max(0, result['total'] - offset))
        complete = offset + len(rows) >= result['total']
        cursor = None if complete else offset + len(rows)
        if (len(rows) != expected_count or type(result['complete']) is not bool or
                result['complete'] != complete or result['next_offset'] != cursor or
                (cursor is not None and (type(result['next_offset']) is not int or cursor > 1_000_000))):
            raise IntegrationError('parse_error')
        fields = {'item_id', 'name', 'path', 'type', 'size', 'children_count'}
        seen = set()
        for row in rows:
            _object(row, fields)
            for key in ('item_id', 'size'):
                _integer(row[key])
            _integer(row['children_count'], -1)
            if row['item_id'] in seen or type(row['type']) is not int or row['type'] not in (6, 7):
                raise IntegrationError('parse_error')
            seen.add(row['item_id'])
            _text(row['name'])
            _text(row['path'])
        return {**{key: result[key] for key in ('source_id', 'session_id', 'sub_session_id',
                                               'parent_id', 'total', 'next_offset', 'complete')},
                'items': [project(row, fields) for row in result['items']], 'warnings': warnings(result)}

    def points_list(self, source_id, page_size=10, offset=0):
        params = {'source_id': source_id, 'page_size': page_size, 'offset': offset}
        validate('udp_recovery_points_list', params)
        result = _object(self.transport.call('udp_recovery_points_list', params),
                         {'source_id', 'points', 'complete', 'next_offset', 'total', 'warnings'},
                         {'points', 'warnings'})
        cursor = result['next_offset']
        if (result['source_id'] != source_id or type(result['complete']) is not bool or
                result['total'] is not None or
                (cursor is not None and (type(cursor) is not int or not offset < cursor <= 1_000_000)) or
                (result['complete'] and cursor is not None)):
            raise IntegrationError('parse_error')
        points = []
        seen = set()
        for row in _rows(result['points'], page_size):
            fields = {'session_id', 'time', 'backup_status', 'encrypt_type', 'catalog_status'}
            _object(row, fields | {'volumes'}, {'volumes'})
            _integer(row['session_id'], 1)
            if row['session_id'] in seen:
                raise IntegrationError('parse_error')
            seen.add(row['session_id'])
            _text(row['time'])
            for key in ('backup_status', 'encrypt_type', 'catalog_status'):
                _integer(row[key])
            volumes = []
            volume_fields = {'sub_session_id', 'display_name', 'guid'}
            for volume in _rows(row['volumes'], 100):
                _object(volume, volume_fields)
                _integer(volume['sub_session_id'], 1)
                _text(volume['display_name'])
                _text(volume['guid'])
                volumes.append(project(volume, volume_fields))
            points.append({**project(row, fields), 'volumes': volumes})
        return {'source_id': source_id, 'points': points, 'complete': result['complete'],
                'next_offset': cursor, 'total': None, 'warnings': warnings(result)}

    def sources_list(self):
        result = _object(self.transport.call('udp_recovery_sources_list', {}), {'sources'}, {'sources', 'warnings'})
        sources = []
        seen = set()
        for row in _rows(result['sources'], 100):
            _object(row, SOURCE_FIELDS)
            for key in SOURCE_FIELDS:
                _text(row[key])
            source_id = row['source_id']
            if re.fullmatch(SOURCE_PATTERN, source_id) is None or source_id in seen:
                raise IntegrationError('parse_error')
            seen.add(source_id)
            sources.append(project(row, SOURCE_FIELDS))
        return {'sources': sources, 'warnings': warnings(result)}
