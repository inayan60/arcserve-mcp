"""Synthetic values in the CLI layout observed in sanitized ARC-007 Q05/Q06.

No operational evidence is copied or required by this offline test suite.
"""
import unittest

from arcserve_mcp.transport import IntegrationError

HEADER = (' NO.                                  HOST  SESS #                        METHOD'
          '                                TYPE      STATUS               START TIME'
          '                 END TIME             SRC DIR                                         FLAGS'
          '                     TAPE NAME                   SERIAL NUMBER TAPE ID SEQ.')


def fixture():
    # Same column widths/adjacent date+source layout as Q06; values synthetic.
    return '\n'.join((HEADER, '-' * 319,
        '   1                           \\\\synthetic       1      Full (Clear Archive Bit)'
        '(Internal error --- Invalid string ID)    Finished      01/01/2000 00:00:00'
        '      01/01/2000 01:00:00UDP Agent RAW Session                         Drive, Agent, Catalog'
        '       synthetic-tape                        SYN00001    a00b    1'))


class CatalogTests(unittest.TestCase):
    def test_tape_session_identity_projection_does_not_expose_content_or_infer_type(self):
        from arcserve_mcp.backup_catalog import parse_tape_sessions
        result = parse_tape_sessions(fixture(), 'a00b:1')
        self.assertEqual(result['sessions'], [dict(row_number='1', session_number='1',
            tape_id='a00b', sequence='1', serial_number='SYN00001')])
        self.assertTrue(result['complete'])
        self.assertNotIn('RAW', str(result))
        self.assertIn('catalog_does_not_prove_physical_media_read', result['warnings'])

    def test_header_without_observed_rows_is_not_proof_of_empty_tape_catalog(self):
        from arcserve_mcp.backup_catalog import parse_tape_sessions
        for text in (HEADER, HEADER + '\n' + '-' * 319, 'unknown format'):
            with self.subTest(text=text), self.assertRaises(IntegrationError) as error:
                parse_tape_sessions(text, 'a00b:1')
            self.assertEqual(error.exception.code, 'contract_unverified')

    def test_sessions_keep_repeated_session_numbers_but_reject_duplicate_rows_and_wrong_media(self):
        from arcserve_mcp.backup_catalog import parse_tape_sessions
        row = fixture().split('\n')[-1]
        second = row.replace('   1 ', '   2 ', 1)
        result = parse_tape_sessions(fixture() + '\n' + second, 'a00b:1')
        self.assertEqual([item['session_number'] for item in result['sessions']], ['1', '1'])
        self.assertEqual(parse_tape_sessions(fixture(), 'A00B:1')['sessions'][0]['tape_id'], 'a00b')
        for text, tape in ((fixture() + '\n' + row, 'a00b:1'), (fixture(), 'b00c:1'),
                           (fixture(), 'a00b:2')):
            with self.subTest(tape=tape), self.assertRaises(IntegrationError) as error:
                parse_tape_sessions(text, tape)
            self.assertEqual(error.exception.code, 'parse_error')
        self.assertFalse(parse_tape_sessions(fixture() + '\nunknown warning', 'a00b:1')['complete'])

    def test_adapter_rejects_malformed_worker_contract(self):
        from arcserve_mcp.backup_catalog import BackupCatalogModule
        valid = dict(tape_id='a00b:1', raw_catalog_text=fixture().split('\n'), complete=True, warnings=[])
        variants = [None, {}, dict(valid, tape_id='a00b'), dict(valid, complete=1),
                    dict(valid, raw_catalog_text='text'), dict(valid, raw_catalog_text=[True]),
                    dict(valid, raw_catalog_text=[fixture()]), dict(valid, warnings='unknown')]
        for value in variants:
            class Worker:
                def call(self, operation, params):
                    return value
            with self.subTest(value=value), self.assertRaises(IntegrationError) as error:
                BackupCatalogModule(Worker()).tape_sessions_list('a00b:1')
            self.assertEqual(error.exception.code, 'parse_error')

    def test_row_budget_and_warning_are_preserved(self):
        from arcserve_mcp.backup_catalog import parse_tape_sessions
        row = fixture().split('\n')[-1]
        text = HEADER + '\n' + '\n'.join(row.replace('   1 ', f'   {number} ', 1) for number in range(1, 202))
        result = parse_tape_sessions(text, 'a00b')
        self.assertEqual(len(result['sessions']), 200)
        self.assertFalse(result['complete'])
        self.assertIn('catalog_incomplete', result['warnings'])

    def test_job_sessions_recognizes_only_observed_empty_catalog_response(self):
        from arcserve_mcp.backup_catalog import BackupCatalogModule, parse_job_sessions
        self.assertEqual(parse_job_sessions('This job has no session.\r\n')['sessions'], [])
        for text in ('', 'This job has no session.\nunknown warning', 'NO. HOST SESS #'):
            with self.subTest(text=text), self.assertRaises(IntegrationError) as error:
                parse_job_sessions(text)
            self.assertEqual(error.exception.code, 'contract_unverified')
        class Worker:
            def call(self, operation, params):
                self.operation, self.params = operation, params
                return {'job_id': params['job_id'], 'raw_catalog_text': ['This job has no session.'],
                        'complete': True, 'warnings': []}
        worker = Worker()
        result = BackupCatalogModule(worker).job_sessions_list('00123')
        self.assertEqual(worker.operation, 'backup_job_sessions_list')
        self.assertEqual(worker.params, {'job_id': '00123'})
        self.assertEqual(result['job_id'], '00123')
        self.assertTrue(result['complete'])
        self.assertEqual(result['sessions'], [])
        for value in (True, 123, '00123\n', ' 00123', '1;erase'):
            with self.subTest(value=value), self.assertRaises(IntegrationError) as error:
                BackupCatalogModule(worker).job_sessions_list(value)
            self.assertEqual(error.exception.code, 'invalid_request')

    def test_adapter_validates_literal_before_call_and_preserves_worker_incompleteness(self):
        from arcserve_mcp.backup_catalog import BackupCatalogModule
        class Worker:
            calls = []
            def call(self, operation, params):
                self.calls.append((operation, params))
                return {'tape_id': params['tape_id'], 'raw_catalog_text': fixture().split('\n'),
                        'complete': False, 'warnings': ['native_stderr', 'private-native-text']}
        worker = Worker()
        module = BackupCatalogModule(worker)
        for value in (True, 12, '', ' a00b:1', 'a00b:1\n', 'a00b:1 -erase', 'a00b::1'):
            with self.subTest(value=value), self.assertRaises(IntegrationError) as error:
                module.tape_sessions_list(value)
            self.assertEqual(error.exception.code, 'invalid_request')
        self.assertEqual(worker.calls, [])
        result = module.tape_sessions_list('a00b:1')
        self.assertEqual(worker.calls, [('backup_tape_sessions_list', {'tape_id': 'a00b:1'})])
        self.assertFalse(result['complete'])
        self.assertIn('native_stderr', result['warnings'])
        self.assertNotIn('private-native-text', result['warnings'])
        self.assertEqual(result['tape_id'], 'a00b:1')


if __name__ == '__main__':
    unittest.main()
