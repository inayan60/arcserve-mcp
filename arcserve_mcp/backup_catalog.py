"""Offline Backup catalog identity parsing; no native execution or enablement.

Layout basis: sanitized ARC-007 Q05/Q06 (Backup 19 CLI r19.0.8398.0).
Only row/session/media identities are projected. TYPE, source and dates are not
interpreted: installed output contains an invalid-string diagnostic and adjacent
end-time/source fields. Evidence remains local and is not a test dependency.
"""
import re

from .transport import IntegrationError
from .contracts import warnings

# Restrictive local subset of the observed hexadecimal tape identities. Bounds
# are broker policy, not a claim about all identifiers accepted by the product.
OPERATIONS = frozenset({'backup_tape_sessions_list', 'backup_job_sessions_list'})


def validate(operation, params):
    if operation not in OPERATIONS:
        raise IntegrationError('operation_not_allowed')
    key, pattern = (('tape_id', r'[A-Fa-f0-9]{1,16}(?::[0-9]{1,10})?')
                    if operation == 'backup_tape_sessions_list' else ('job_id', r'[0-9]{1,20}'))
    if (type(params) is not dict or set(params) != {key}
            or type(params[key]) is not str or re.fullmatch(pattern, params[key]) is None):
        raise IntegrationError('invalid_request')


class BackupCatalogModule:
    """Adapter for the proposed fixed worker operation, not enabled by default."""
    def __init__(self, transport):
        self.transport = transport

    def tape_sessions_list(self, tape_id):
        return self._sessions('backup_tape_sessions_list', 'tape_id', tape_id,
                              lambda text: parse_tape_sessions(text, tape_id))

    def job_sessions_list(self, job_id):
        # Historical JOBID, never the queue JOB#; no numeric normalization.
        return self._sessions('backup_job_sessions_list', 'job_id', job_id, parse_job_sessions)

    def _sessions(self, operation, key, identity, parser):
        params = {key: identity}
        validate(operation, params)
        result = self.transport.call(operation, params)
        if type(result) is not dict or result.get(key) != identity or type(result.get('complete')) is not bool:
            raise IntegrationError('parse_error')
        lines = result.get('raw_catalog_text')
        if type(lines) is not list or len(lines) > 10000 or any(type(line) is not str or '\n' in line or '\r' in line for line in lines):
            raise IntegrationError('parse_error')
        data = parser('\n'.join(lines))
        data[key] = identity
        data['complete'] = data['complete'] and result['complete']
        data['warnings'] = warnings(result, data['warnings'])
        if 'native_stderr' in data['warnings'] or 'catalog_incomplete' in data['warnings']:
            data['complete'] = False
        return data


def parse_job_sessions(text):
    """Only the empty response is grounded by sanitized ARC-007 Q04.

    Nonempty output must stay blocked until an approved sanitized fixture proves
    its layout. Do not assume that tapesessions and jobsessions share columns.
    """
    if type(text) is not str or text.strip(' \r\n') != 'This job has no session.':
        raise IntegrationError('contract_unverified')
    return {'sessions': [], 'complete': True,
            'warnings': ['catalog_does_not_prove_physical_media_read']}

_HEADER = ('NO. HOST SESS # METHOD TYPE STATUS START TIME END TIME SRC DIR FLAGS '
           'TAPE NAME SERIAL NUMBER TAPE ID SEQ.')
_ROW = re.compile(r'^\s*([0-9]+)\s+\S+\s+([0-9]+)\s+.+?\s+([A-Za-z0-9_-]{1,64})'
                  r'\s+([A-Fa-f0-9]{1,16})\s+([0-9]{1,10})\s*$')
_DEFAULT_WARNINGS = ['catalog_does_not_prove_physical_media_read',
                     'session_metadata_not_projected']


def parse_tape_sessions(text, tape):
    """Parse the observed identity-only layout, not a universal CLI grammar."""
    if type(tape) is not str or re.fullmatch(r'[A-Fa-f0-9]{1,16}(?::[0-9]{1,10})?', tape) is None:
        raise IntegrationError('invalid_request')
    if type(text) is not str or len(text) > 1048576:
        raise IntegrationError('parse_error')
    tape_id, _, sequence = tape.partition(':')
    rows, seen, header, incomplete = [], set(), False, False
    for line in text.split('\n'):
        line = line.removesuffix('\r')
        if not line.strip() or re.fullmatch(r'\s*-+\s*', line):
            continue
        if ' '.join(line.split()) == _HEADER and not header:
            header = True
            continue
        match = _ROW.fullmatch(line) if header and len(line) <= 4096 else None
        if match is None or any(ord(c) < 32 or ord(c) == 127 for c in line):
            incomplete = True
            continue
        number, session, serial, returned_tape, returned_sequence = match.groups()
        # The CLI echoes hexadecimal digits in its own case. Compare the
        # identity case-insensitively without rewriting either literal.
        if returned_tape.lower() != tape_id.lower() or (sequence and returned_sequence != sequence) or number in seen:
            raise IntegrationError('parse_error')
        seen.add(number)
        if len(rows) >= 200:
            incomplete = True
            continue
        rows.append(dict(row_number=number, session_number=session, serial_number=serial,
                         tape_id=returned_tape, sequence=returned_sequence))
    if not header or not rows:
        raise IntegrationError('contract_unverified')
    return {'sessions': rows, 'complete': not incomplete,
            'warnings': [*_DEFAULT_WARNINGS, *(['catalog_incomplete'] if incomplete else [])]}
