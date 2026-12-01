"""Bounded scalar projections and fixed warning vocabulary shared by adapters."""
from .transport import IntegrationError

SAFE_WARNINGS = frozenset({'logout_failed', 'native_stderr', 'catalog_incomplete',
                          'raw_catalog_text_not_parsed_entities', 'enablement_is_not_live_validation'})


def project(row, fields):
    result = {}
    for key, value in row.items():
        if key not in fields:
            continue
        if value is not None and type(value) not in (str, bool, int):
            raise IntegrationError('parse_error')
        if isinstance(value, str) and (len(value) > 2048 or any(ord(c) < 32 or ord(c) == 127 for c in value)):
            raise IntegrationError('parse_error')
        if type(value) is int and not -(2**63) <= value < 2**63:
            raise IntegrationError('parse_error')
        result[key] = value
    return result


def warnings(result, defaults=()):
    raw = result.get('warnings', [])
    if type(raw) is not list or any(type(value) is not str for value in raw):
        raise IntegrationError('parse_error')
    return list(dict.fromkeys([*defaults, *(value for value in raw if value in SAFE_WARNINGS)]))
