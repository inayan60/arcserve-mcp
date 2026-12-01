"""Independent Backup metadata module; native rights stay at the worker."""
import re
from .transport import IntegrationError
from .contracts import project, warnings

SENSITIVE = re.compile(r'pass(word|wd)?|pwd|user.?name|login|session.?id|secret|token|cookie|credential|auth(orization)?|api.?key|private.?key|://[^\s/]+@', re.I)


class BackupModule:
    def __init__(self, transport):
        self.transport = transport

    def jobs_list(self):
        result = self.transport.call('backup_jobs_list', {})
        rows = result.get('jobs')
        if type(rows) is not list or len(rows) > 200 or any(type(r) is not dict for r in rows):
            raise IntegrationError('parse_error')
        return {'jobs': [project(row, {'job_number', 'job_id', 'status'}) for row in rows],
                'complete': result.get('complete') is True,
                'warnings': warnings(result, ['job_number_and_job_id_are_distinct', 'status_is_native_first_token'])}

    def devices_list(self):
        result = self.transport.call('backup_devices_list', {})
        rows = result.get('raw_catalog_text')
        if type(rows) is not list or any(type(r) is not str for r in rows):
            raise IntegrationError('parse_error')
        safe = [line for line in rows[:200] if len(line) <= 2048 and not SENSITIVE.search(line)
                and not re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', line)]
        return {'observations': safe,
                'complete': result.get('complete') is True and len(safe) == len(rows),
                'warnings': warnings(result, ['raw_catalog_text_not_parsed_entities', 'catalog_does_not_prove_physical_media_read'])}
