"""Synthetic approved-restore contract tests; no product connectivity."""
import unittest
from arcserve_mcp.service import IntegrationService
from arcserve_mcp.transport import IntegrationError, SshWorkerTransport

RID = '12345678-1234-4234-8234-123456789abc'

class RestoreTests(unittest.TestCase):
    def test_selection_closed_validation_at_service_and_transport(self):
        from arcserve_mcp.restore import validate
        import json
        from types import SimpleNamespace
        base = dict(source_id='sample-source', session_id=1, sub_session_id=1,
                    parent_id=-1, item_id=0, request_id=RID)
        invalid = {'source_id': ['X', 'x\n', {}], 'session_id': [0, 2**31, True, '1'],
                   'sub_session_id': [0, 2**31, False], 'parent_id': [-2, 2**63, True],
                   'item_id': [-1, 2**63, True], 'request_id': [RID.upper(), None, 'bad'],
                   'destination_id': ['elsewhere', None], 'offset': [-1, 1000001, True],
                   'path': ['C:\\private'], 'overwrite': [False]}
        denied = SshWorkerTransport(runner=lambda *a, **k: self.fail('launched'))
        for key, values in invalid.items():
            for value in values:
                params = {**base, key: value}
                for action in (lambda: validate('udp_restore_selection_submit', params),
                               lambda: denied.call('udp_restore_selection_submit', params)):
                    with self.subTest(params=params), self.assertRaises(IntegrationError) as raised:
                        action()
                    self.assertEqual(raised.exception.code, 'invalid_request')
        for key in base:
            with self.assertRaises(IntegrationError):
                validate('udp_restore_selection_submit', {k: v for k, v in base.items() if k != key})
        calls = []
        def runner(command, **kwargs):
            calls.append(json.loads(kwargs['input']))
            return SimpleNamespace(returncode=0, stdout=b'{"ok":true,"data":{}}')
        transport = SshWorkerTransport(runner=runner)
        for params in (base, {**base, 'session_id': 2**31-1, 'sub_session_id': 2**31-1,
                             'parent_id': 2**63-1, 'item_id': 2**63-1, 'offset': 1000000,
                             'destination_id': 'demo-private-files'}):
            self.assertEqual(transport.call('udp_restore_selection_submit', params), {})
            self.assertEqual(calls[-1], {'operation': 'udp_restore_selection_submit', 'params': params})

    def test_selection_submit_delegates_exact_ids_and_projects_result(self):
        class Boundary:
            def call(self, operation, params):
                self.seen = operation, params
                return {**params, 'profile_id': 'selected-file', 'state': 'submitted',
                        'source_file': 'C:\\sample.txt', 'expected_bytes': 12, 'verified': False,
                        'password': 'private'}
        boundary = Boundary()
        result = IntegrationService(boundary).udp_restore_selection_submit('sample-source', 7, 1, -1, 0, RID)
        self.assertEqual(boundary.seen, ('udp_restore_selection_submit', dict(source_id='sample-source',
            session_id=7, sub_session_id=1, parent_id=-1, item_id=0, request_id=RID,
            destination_id='demo-private-files', offset=0)))
        self.assertEqual(result['item_id'], 0)
        self.assertEqual(result['expected_bytes'], 12)
        self.assertNotIn('password', result)

    def test_restore_slice_uses_only_approved_profile_and_request_id(self):
        class Boundary:
            def call(self, operation, params):
                self.seen = operation, params
                return {'request_id': RID, 'profile_id': 'one-file', 'state': 'outcome_unknown',
                        'password': 'synthetic-private'}
        boundary = Boundary()
        result = IntegrationService(boundary).udp_restore_submit('one-file', RID)
        self.assertEqual(boundary.seen, ('udp_restore_submit', {'profile_id': 'one-file', 'request_id': RID}))
        self.assertEqual(result['state'], 'outcome_unknown')
        self.assertNotIn('password', result)

    def test_transport_denies_forbidden_fields_and_noncanonical_uuid(self):
        transport = SshWorkerTransport(runner=lambda *a, **k: self.fail('must not launch'))
        for params in ({'profile_id':'one-file','request_id':RID,'destination':'C:\\x'},
                       {'profile_id':'one-file','request_id':RID.upper()},
                       {'profile_id':'../x','request_id':RID}, {'profile_id':'one-file'}):
            with self.subTest(params=params), self.assertRaises(IntegrationError) as error:
                transport.call('udp_restore_submit', params)
            self.assertEqual(error.exception.code, 'invalid_request')
