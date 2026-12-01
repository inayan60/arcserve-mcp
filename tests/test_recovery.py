"""Offline recovery discovery contract tests with synthetic worker data."""
import unittest
from copy import deepcopy
from arcserve_mcp.service import IntegrationService
from arcserve_mcp.transport import IntegrationError, SshWorkerTransport


class Worker:
    def __init__(self, data):
        self.data = data
        self.calls = []

    def call(self, operation, params):
        self.calls.append((operation, params))
        return deepcopy(self.data)


SOURCE = {'source_id': 'sample-source', 'source_host': 'sample-host',
          'volume': 'C:', 'destination_id': 'sample-destination'}


POINT = {'session_id': 7, 'time': '2026-11-01T00:00:00Z', 'backup_status': 1,
         'encrypt_type': 0, 'catalog_status': 1,
         'volumes': [{'sub_session_id': 1, 'display_name': 'C:', 'guid': 'sample-guid'}]}
PAGE = {'source_id': SOURCE['source_id'], 'points': [POINT], 'complete': False,
        'next_offset': 4, 'total': None, 'warnings': []}


class RecoveryTests(unittest.TestCase):
    def test_catalog_preserves_native_unknown_children_count(self):
        row = dict(item_id=1, name='sample.txt', path='C:\\', type=7,
                   size=12, children_count=-1)
        page = dict(source_id='sample-source', session_id=1, sub_session_id=1,
                    parent_id=-1, items=[row], total=1, next_offset=None,
                    complete=True, warnings=[])
        result = IntegrationService(Worker(page)).udp_recovery_items_list('sample-source', 1, 1)
        self.assertEqual(result['items'][0]['children_count'], -1)

    def test_catalog_transport_upper_bounds_and_duplicate_item_ids(self):
        import json
        from types import SimpleNamespace
        calls = []
        def runner(command, **kwargs):
            calls.append(json.loads(kwargs['input']))
            return SimpleNamespace(returncode=0, stdout=b'{"ok":true,"data":{}}')
        params = dict(source_id='sample-source', session_id=2147483647, sub_session_id=2147483647,
                      parent_id=9223372036854775807, page_size=100, offset=1000000)
        self.assertEqual(SshWorkerTransport(runner=runner).call('udp_recovery_items_list', params), {})
        self.assertEqual(calls, [{'operation': 'udp_recovery_items_list', 'params': params}])
        row = dict(item_id=9223372036854775807, name='sample', path='C:\\sample', type=7, size=1, children_count=0)
        page = dict(source_id='sample-source', session_id=2147483647, sub_session_id=2147483647,
                    parent_id=9223372036854775807, items=[row], total=1000001, next_offset=None, complete=True, warnings=[])
        self.assertEqual(IntegrationService(Worker(page)).udp_recovery_items_list(**params)['items'], [row])
        with self.assertRaises(IntegrationError) as raised:
            IntegrationService(Worker({**page, 'items': [row, row], 'total': 1000002})).udp_recovery_items_list(**params)
        self.assertEqual(raised.exception.code, 'parse_error')

    def test_catalog_and_selection_capabilities_require_explicit_flags(self):
        for state in ({}, {'recoveryCatalogEnabled': True, 'recoverySelectionEnabled': True},
                      {'recoveryCatalogEnabled': True, 'recoverySelectionEnabled': True, 'outcomeUnknown': True}):
            value = IntegrationService(Worker(state)).capabilities()
            for key, flag in [('recovery_items_list', 'recoveryCatalogEnabled'),
                              ('selected_file_restore', 'recoverySelectionEnabled')]:
                self.assertEqual(value['modules']['udp'][key],
                                 'enabled' if state.get(flag) is True and not state.get('outcomeUnknown') else 'blocked')
            self.assertEqual(value['selected_restore_max_bytes'], 67108864)
            self.assertEqual(value['selected_restore_objects'], ['file'])
            self.assertEqual(value['selected_restore_destination'], 'demo-private-files')

    def test_catalog_input_bounds_before_worker_and_transport(self):
        base = dict(source_id='sample-source', session_id=1, sub_session_id=1)
        invalid = {'source_id': ['X', 'x\n', True], 'session_id': [0, 2147483648, True, '1'],
                   'sub_session_id': [0, 2147483648, False], 'parent_id': [-2, 2**63, True],
                   'page_size': [0, 101, True], 'offset': [-1, 1000001, False]}
        for key, values in invalid.items():
            for value in values:
                params = {**base, key: value}
                worker = Worker({})
                for action in (lambda: IntegrationService(worker).udp_recovery_items_list(**params),
                               lambda: SshWorkerTransport(runner=lambda *a, **k: self.fail('launched')).call('udp_recovery_items_list', params)):
                    with self.subTest(params=params), self.assertRaises(IntegrationError) as raised:
                        action()
                    self.assertEqual(raised.exception.code, 'invalid_request')
                self.assertEqual(worker.calls, [])

    def test_catalog_output_shape_identity_bounds_and_pagination(self):
        row = dict(item_id=0, name='sample', path='C:\\sample', type=6, size=0, children_count=1)
        page = dict(source_id='sample-source', session_id=1, sub_session_id=1, parent_id=-1,
                    items=[row], total=2, next_offset=1, complete=False, warnings=[])
        bad = [None, {}, {**page, 'items': [row, row]}, {**page, 'items': []}]
        for key, values in {'source_id': ['other', {}], 'session_id': [True, 2],
                            'sub_session_id': [False, 2], 'parent_id': [False, 0],
                            'total': [-1, True, 0, 2**63], 'complete': [True, 'false'],
                            'next_offset': [None, True, 0, 2, 1000001],
                            'warnings': ['bad'], 'secret': [{'password': 'private'}]}.items():
            bad += [{**page, key: value} for value in values]
        for key, values in {'item_id': [-1, True, 2**63], 'name': ['', {}], 'path': [False, 'x\n'],
                            'type': [True, 5, 8], 'size': [-1, True, 2**63],
                            'children_count': [-2, False, 2**63], 'secret': [{'password': 'private'}]}.items():
            bad += [{**page, 'items': [{**row, key: value}]} for value in values]
        for data in bad:
            with self.subTest(data=data), self.assertRaises(IntegrationError) as raised:
                IntegrationService(Worker(data)).udp_recovery_items_list('sample-source', 1, 1, page_size=1)
            self.assertEqual(raised.exception.code, 'parse_error')
        for data, offset in [(page, 0), ({**page, 'items': [], 'total': 0, 'complete': True, 'next_offset': None}, 0),
                             ({**page, 'items': [], 'total': 2, 'complete': True, 'next_offset': None}, 9)]:
            result = IntegrationService(Worker(data)).udp_recovery_items_list('sample-source', 1, 1, page_size=1, offset=offset)
            self.assertEqual(result['items'], data['items'])

    def test_catalog_items_page_delegates_and_projects(self):
        row = {'item_id': 0, 'name': 'sample.txt', 'path': 'C:\\sample.txt',
               'type': 7, 'size': 12, 'children_count': 0}
        page = {'source_id': 'sample-source', 'session_id': 7, 'sub_session_id': 1,
                'parent_id': -1, 'items': [{**row, 'password': 'private'}],
                'total': 1, 'next_offset': None, 'complete': True, 'warnings': []}
        worker = Worker(page)
        result = IntegrationService(worker).udp_recovery_items_list('sample-source', 7, 1)
        self.assertEqual(result['items'], [row])
        self.assertEqual(worker.calls, [('udp_recovery_items_list', {
            'source_id': 'sample-source', 'session_id': 7, 'sub_session_id': 1,
            'parent_id': -1, 'page_size': 10, 'offset': 0})])
        self.assertEqual(result['observation']['operation'], 'udp_recovery_items_list')

    def test_transport_recovery_dispatch_and_closed_validation(self):
        import json
        from types import SimpleNamespace
        calls = []
        def runner(command, **kwargs):
            calls.append(json.loads(kwargs['input']))
            return SimpleNamespace(returncode=0, stdout=b'{"ok":true,"data":{}}')
        transport = SshWorkerTransport(runner=runner)
        for operation, params in [('udp_recovery_sources_list', {}),
                                  ('udp_recovery_points_list', {'source_id': 'sample-source'}),
                                  ('udp_recovery_points_list', {'source_id': 'x', 'page_size': 100, 'offset': 1000000})]:
            self.assertEqual(transport.call(operation, params), {})
            self.assertEqual(calls[-1], {'operation': operation, 'params': params})
        before = len(calls)
        for operation, params in [('udp_recovery_sources_list', {'command': 'x'}),
                                  ('udp_recovery_points_list', {}),
                                  ('udp_recovery_points_list', {'source_id': 'x', 'extra': 1}),
                                  ('udp_recovery_points_list', {'source_id': 'x', 'page_size': True}),
                                  ('udp_recovery_points_list', {'source_id': 'x', 'offset': -1}),
                                  ('udp_recovery_points_list', {'source_id': 'X'}),
                                  ('udp_recovery_points_list', [])]:
            with self.subTest(operation=operation, params=params):
                with self.assertRaises(IntegrationError) as raised:
                    transport.call(operation, params)
                self.assertEqual(raised.exception.code, 'invalid_request')
        self.assertEqual(len(calls), before)

    def test_invalid_inputs_never_reach_worker(self):
        for params in ({'source_id': '../x'}, {'source_id': 'Upper'}, {'source_id': 'x\n'},
                       {'source_id': ''}, {'source_id': True}, {'source_id': 'x' * 65},
                       {'source_id': 'x', 'page_size': True}, {'source_id': 'x', 'page_size': '10'},
                       {'source_id': 'x', 'page_size': 0}, {'source_id': 'x', 'page_size': 101},
                       {'source_id': 'x', 'offset': -1}, {'source_id': 'x', 'offset': 1000001},
                       {'source_id': 'x', 'offset': False}):
            worker = Worker(PAGE)
            with self.subTest(params=params), self.assertRaises(IntegrationError) as raised:
                IntegrationService(worker).udp_recovery_points_list(**params)
            self.assertEqual(raised.exception.code, 'invalid_request')
            self.assertEqual(worker.calls, [])

    def test_malformed_sources_are_rejected_without_private_output(self):
        cases = [None, {'sources': None}, {'sources': [SOURCE] * 101},
                 {'sources': [{**SOURCE, 'source_host': {'password': 'synthetic-private'}}]},
                 {'sources': [{**SOURCE, 'secret': {'password': 'synthetic-private'}}]},
                 {'sources': [{**SOURCE, 'source_id': 'INVALID'}]},
                 {'sources': [{**SOURCE, 'volume': False}]},
                 {'sources': [{**SOURCE, 'destination_id': -1}]},
                 {'sources': [SOURCE, SOURCE]}, {'sources': [{}]}]
        for data in cases:
            with self.subTest(data=data), self.assertRaises(IntegrationError) as raised:
                IntegrationService(Worker(data)).udp_recovery_sources_list()
            self.assertEqual(raised.exception.code, 'parse_error')
            self.assertNotIn('synthetic-private', str(raised.exception))

    def test_malformed_pages_are_rejected(self):
        cases = [None, {}, {**PAGE, 'source_id': 'other'}, {**PAGE, 'points': [POINT, POINT]},
                 {**PAGE, 'points': [POINT] * 101}, {**PAGE, 'points': None},
                 {**PAGE, 'complete': 'true'}, {**PAGE, 'complete': True},
                 {**PAGE, 'next_offset': -1}, {**PAGE, 'next_offset': True},
                 {**PAGE, 'next_offset': 1000001}, {**PAGE, 'next_offset': 0},
                 {**PAGE, 'total': 123}, {**PAGE, 'warnings': 'private'},
                 {**PAGE, 'secret': {'password': 'synthetic-private'}}]
        for key, values in {'session_id': [-1, 0, True, '7'], 'time': [None, {}, 'bad\n'],
                            'backup_status': [False, '1', -1], 'encrypt_type': [None, -1],
                            'catalog_status': [{}, -1], 'volumes': [None, [{}]]}.items():
            cases += [{**PAGE, 'points': [{**POINT, key: value}]} for value in values]
        for key, value in [('sub_session_id', -1), ('sub_session_id', True),
                           ('display_name', {}), ('guid', False), ('secret', {'password': 'private'})]:
            cases.append({**PAGE, 'points': [{**POINT, 'volumes': [{**POINT['volumes'][0], key: value}]}]})
        for data in cases:
            with self.subTest(data=data), self.assertRaises(IntegrationError) as raised:
                IntegrationService(Worker(data)).udp_recovery_points_list('sample-source')
            self.assertEqual(raised.exception.code, 'parse_error')

    def test_empty_terminal_page_and_safe_warning_projection(self):
        page = {**PAGE, 'points': [], 'complete': True, 'next_offset': None,
                'warnings': ['catalog_incomplete', 'synthetic-private']}
        result = IntegrationService(Worker(page)).udp_recovery_points_list('sample-source')
        self.assertEqual(result['points'], [])
        self.assertTrue(result['complete'])
        self.assertEqual(result['warnings'], ['catalog_incomplete'])

    def test_recovery_enablement_requires_worker_confirmation_and_availability(self):
        for state, expected in [({}, 'contract_unverified'),
                                ({'recoveryBrowseEnabled': True}, 'enabled'),
                                ({'recoveryBrowseEnabled': False}, 'contract_unverified'),
                                ({'recoveryBrowseEnabled': True, 'outcomeUnknown': True}, 'blocked')]:
            self.assertEqual(IntegrationService(Worker(state)).capabilities()['modules']['udp']['recovery_points_list'], expected)

    def test_points_page_preserves_contract_and_delegates_exactly(self):
        worker = Worker(PAGE)
        service = IntegrationService(worker)
        self.assertTrue(callable(getattr(service, 'udp_recovery_points_list', None)))
        result = service.udp_recovery_points_list('sample-source', 3, 1)
        self.assertEqual({k: v for k, v in result.items() if k != 'observation'}, PAGE)
        self.assertEqual(worker.calls, [('udp_recovery_points_list',
                                       {'source_id': 'sample-source', 'page_size': 3, 'offset': 1})])
        self.assertEqual(result['observation']['operation'], 'udp_recovery_points_list')

    def test_sources_are_reusable_allowlisted_and_observed(self):
        worker = Worker({'sources': [{**SOURCE, 'password': 'synthetic-private'}], 'warnings': []})
        service = IntegrationService(worker)
        self.assertTrue(callable(getattr(service, 'udp_recovery_sources_list', None)))
        result = service.udp_recovery_sources_list()
        self.assertEqual(result['sources'], [SOURCE])
        self.assertEqual(result['warnings'], [])
        self.assertEqual(result['observation']['operation'], 'udp_recovery_sources_list')
        self.assertEqual(worker.calls, [('udp_recovery_sources_list', {})])
        self.assertNotIn('synthetic-private', str(result))
