"""Offline MCP protocol tests using explicitly synthetic service responses."""
import importlib.util
import unittest
from contextlib import asynccontextmanager

MCP_AVAILABLE = importlib.util.find_spec("mcp") is not None


class SyntheticService:
    """Synthetic fixtures only; never connects to backup infrastructure."""

    def capabilities(self):
        return {"synthetic": True, "mode": "metadata-only"}

    def udp_nodes_list(self, page_size=10, offset=0):
        return {"synthetic": True, "page_size": page_size, "offset": offset}

    def udp_recovery_sources_list(self):
        return {'sources': []}

    def udp_recovery_points_list(self, source_id, page_size=10, offset=0):
        return {'source_id': source_id, 'page_size': page_size, 'offset': offset}

    def udp_recovery_items_list(self, source_id, session_id, sub_session_id, parent_id=-1, page_size=10, offset=0):
        return dict(source_id=source_id, session_id=session_id, sub_session_id=sub_session_id,
                    parent_id=parent_id, page_size=page_size, offset=offset)

    def udp_restore_selection_submit(self, source_id, session_id, sub_session_id, parent_id, item_id,
                                     request_id, destination_id='demo-private-files', offset=0):
        return dict(source_id=source_id, session_id=session_id, sub_session_id=sub_session_id,
                    parent_id=parent_id, item_id=item_id, request_id=request_id,
                    destination_id=destination_id, offset=offset, state='outcome_unknown')

    def backup_jobs_list(self):
        return {"synthetic": True, "jobs": []}

    def backup_devices_list(self):
        return {"synthetic": True, "devices": []}

    def udp_restore_profiles_list(self):
        return {'profiles': [{'profile_id': 'one-file'}]}

    def udp_restore_submit(self, profile_id, request_id):
        return {'profile_id': profile_id, 'request_id': request_id, 'state': 'outcome_unknown'}

    def udp_restore_status(self, request_id):
        return {'request_id': request_id, 'state': 'outcome_unknown'}


@unittest.skipUnless(MCP_AVAILABLE, "optional MCP dependency is not installed")
class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def test_catalog_asgi_runs_real_service_output_validation(self):
        from arcserve_mcp.service import IntegrationService
        from copy import deepcopy
        class Worker:
            def __init__(self, data):
                self.data = data

            def call(self, operation, params):
                return deepcopy(self.data)
        page = dict(source_id='sample-source', session_id=1, sub_session_id=1, parent_id=-1,
                    items=[dict(item_id=0, name='sample', path='C:\\sample', type=7, size=12, children_count=0)],
                    total=1, complete=True, next_offset=None, warnings=[])
        worker = Worker(page)
        async with self.client(IntegrationService(worker)) as session:
            arguments = dict(source_id='sample-source', session_id=1, sub_session_id=1)
            result = await session.call_tool('arcserve_udp_recovery_items_list', arguments)
            self.assertFalse(result.is_error)
            self.assertEqual(result.structured_content['items'], page['items'])
            worker.data = {**page, 'private': {'password': 'synthetic-private'}}
            result = await session.call_tool('arcserve_udp_recovery_items_list', arguments)
            self.assertTrue(result.is_error)
            self.assertEqual(result.structured_content['error']['code'], 'parse_error')
            self.assertNotIn('synthetic-private', result.model_dump_json())

    async def test_catalog_and_selection_real_asgi_closed_strict_contract(self):
        base = dict(source_id='sample-source', session_id=1, sub_session_id=1)
        rid = '12345678-1234-4234-8234-123456789abc'
        async with self.client() as session:
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            for suffix, args in [('udp_recovery_items_list', base),
                                 ('udp_restore_selection_submit', {**base, 'parent_id': -1, 'item_id': 0, 'request_id': rid})]:
                name = 'arcserve_' + suffix
                self.assertIn(name, tools)
                tool = tools[name]
                assert tool.annotations is not None
                self.assertFalse(tool.input_schema['additionalProperties'])
                self.assertTrue(tool.annotations.idempotent_hint)
                self.assertEqual(tool.annotations.read_only_hint, suffix == 'udp_recovery_items_list')
                self.assertEqual(tool.input_schema['properties']['session_id']['maximum'], 2147483647)
                self.assertEqual(tool.input_schema['properties']['parent_id']['maximum'], 9223372036854775807)
                invalid = {'source_id': ['X', 'x\n', True], 'session_id': [0, 2147483648, True, '1'],
                           'sub_session_id': [0, 2147483648], 'parent_id': [-2, 2**63, True],
                           'offset': [-1, 1000001, False], 'source_file': ['C:\\x'], 'overwrite': [False]}
                if suffix == 'udp_recovery_items_list':
                    invalid['page_size'] = [0, 101, True, '1']
                else:
                    invalid.update(item_id=[-1, 2**63, True], request_id=[rid.upper(), 'bad'],
                                   destination_id=['elsewhere'])
                for key, values in invalid.items():
                    for value in values:
                        with self.subTest(name=name, key=key, value=value):
                            self.assertTrue((await session.call_tool(name, {**args, key: value})).is_error)
                self.assertTrue((await session.call_tool(name, {})).is_error)
                result = await session.call_tool(name, args)
                self.assertFalse(result.is_error)
                self.assertEqual(result.structured_content['parent_id'], -1)
                self.assertEqual(result.structured_content['offset'], 0)
                upper = {**args, 'session_id': 2147483647, 'sub_session_id': 2147483647,
                         'parent_id': 9223372036854775807, 'offset': 1000000}
                if suffix == 'udp_restore_selection_submit':
                    upper['item_id'] = 9223372036854775807
                self.assertFalse((await session.call_tool(name, upper)).is_error)

    @asynccontextmanager
    async def client(self, service=None):
        import httpx2
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client
        from arcserve_mcp.server import create_app

        app = create_app(service or SyntheticService(), token="synthetic-test-only")
        async with app.router.lifespan_context(app):
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app),
                headers={"Authorization": "Bearer synthetic-test-only"},
            ) as http:
                async with streamable_http_client(
                    "http://127.0.0.1:8002/mcp", http_client=http
                ) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        yield session

    async def test_backup_catalog_roundtrip_and_closed_arguments(self):
        from arcserve_mcp.service import IntegrationService
        calls = []
        class Worker:
            def call(self, op, params):
                calls.append((op, params))
                return {'tape_id': params['tape_id'], 'complete': True, 'warnings': [],
                        'raw_catalog_text': [
                            'NO. HOST SESS # METHOD TYPE STATUS START TIME END TIME SRC DIR FLAGS TAPE NAME SERIAL NUMBER TAPE ID SEQ.',
                            '1 synthetic 3 projected SERIAL01 f00a 1']}

        async with self.client(IntegrationService(Worker())) as session:
            name = 'arcserve_backup_tape_sessions_list'
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            self.assertTrue(tools[name].annotations.read_only_hint)
            self.assertFalse(tools[name].input_schema['additionalProperties'])
            for args in ({'tape_id': 'f00a --quiet'}, {'tape_id': 123}, {'tape_id': 'f00a:1', 'host': 'other'}):
                self.assertTrue((await session.call_tool(name, args)).is_error)
            result = await session.call_tool(name, {'tape_id': 'f00a:1'})
            self.assertFalse(result.is_error)
            self.assertEqual(result.structured_content['sessions'][0]['session_number'], '3')
            self.assertNotIn('raw_catalog_text', result.structured_content)
        self.assertEqual(calls, [('backup_tape_sessions_list', {'tape_id': 'f00a:1'})])

    async def test_backup_tape_restore_roundtrip_through_restricted_worker(self):
        import json
        from types import SimpleNamespace
        from arcserve_mcp.service import IntegrationService
        from arcserve_mcp.transport import IntegrationError, SshWorkerTransport

        rid = '12345678-1234-4234-8234-123456789abc'
        submit = {'profile_id': 'one-tape-file', 'request_id': rid}
        status = {'request_id': rid}
        submit_op, status_op = 'backup.tape_restore.submit', 'backup.tape_restore.status'
        pending = dict(submit, state='submitted', job_number=17, verified=False,
                       bytes_read=None, sha256=None)
        finished = dict(pending, state='finished', verified=True, bytes_read=12, sha256='a'*64)
        calls = []
        response = {}

        def runner(command, **kwargs):
            self.assertEqual(command[-1], 'arcserve-mcp')
            call = json.loads(kwargs['input'])
            calls.append((call['operation'], call['params']))
            if call['operation'] == 'capabilities':
                reply = {'ok': True, 'data': response}
            elif call['operation'] == submit_op:
                reply = {'ok': True, 'data': response or pending}
            else:
                self.assertEqual(call['operation'], status_op)
                reply = {'ok': True, 'data': response or finished}
            return SimpleNamespace(returncode=0, stdout=json.dumps(reply).encode())

        transport = SshWorkerTransport(runner=runner)
        async with self.client(IntegrationService(transport)) as session:
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            for suffix, op, args, read_only in (
                ('submit', submit_op, submit, False), ('status', status_op, status, True),
            ):
                name = 'arcserve_backup_tape_restore_' + suffix
                self.assertIn(name, tools)
                tool = tools[name]
                self.assertEqual(set(tool.input_schema['required']), set(args))
                self.assertFalse(tool.input_schema['additionalProperties'])
                self.assertEqual(tool.annotations.read_only_hint, read_only)
                self.assertFalse(tool.annotations.destructive_hint)
                self.assertTrue(tool.annotations.idempotent_hint)
                for bad in ({}, {**args, 'request_id': rid.upper()}, {**args, 'job_number': 17},
                            {**args, 'destination': 'elsewhere'}, {**args, 'profile_id': '../x'}):
                    before = len(calls)
                    self.assertTrue((await session.call_tool(name, bad)).is_error)
                    with self.assertRaises(IntegrationError) as error:
                        transport.call(op, bad)
                    self.assertEqual(error.exception.code, 'invalid_request')
                    self.assertEqual(len(calls), before)
                result = await session.call_tool(name, args)
                self.assertFalse(result.is_error)
                self.assertEqual(result.structured_content['job_number'], 17)
                self.assertFalse(result.structured_content['verified'])
                self.assertFalse(result.structured_content['tape_verified'])
                self.assertEqual(calls[-1], (op, args))

            name = 'arcserve_backup_tape_restore_status'
            response = dict(finished, tape_verified=True, tape_id='F00A:1', tape_serial='TEST01',
                            session_number=3, warnings=['native_stderr', 'synthetic-private'],
                            job_id=22, native_output='synthetic-private')
            result = await session.call_tool(name, status)
            self.assertFalse(result.is_error)
            self.assertTrue(result.structured_content['verified'])
            self.assertTrue(result.structured_content['tape_verified'])
            self.assertEqual(result.structured_content['bytes_read'], 12)
            self.assertEqual(result.structured_content['warnings'], ['native_stderr'])
            self.assertNotIn('job_id', result.structured_content)
            self.assertNotIn('synthetic-private', result.model_dump_json())

            for bad in (dict(finished, request_id='different'), dict(finished, state='wrong'),
                        dict(finished, job_number=True), dict(finished, job_number=0),
                        dict(finished, bytes_read=True), dict(finished, sha256='invalid'),
                        dict(finished, verified='true')):
                response = dict(bad, native_output='synthetic-private')
                result = await session.call_tool(name, status)
                self.assertTrue(result.is_error)
                self.assertEqual(result.structured_content['error']['code'], 'parse_error')
                self.assertNotIn('synthetic-private', result.model_dump_json())

            response = dict(pending, profile_id='different')
            result = await session.call_tool('arcserve_backup_tape_restore_submit', submit)
            self.assertTrue(result.is_error)
            self.assertEqual(result.structured_content['error']['code'], 'parse_error')

            for response, expected in (({'backupEnabled': True}, 'blocked'),
                                       ({'backupTapeRestoreEnabled': True}, 'approved_profiles_only'),
                                       ({'backupTapeRestoreEnabled': True, 'outcomeUnknown': True}, 'blocked')):
                result = await session.call_tool('arcserve_capabilities_get', {})
                self.assertFalse(result.is_error)
                self.assertEqual(result.structured_content['modules']['backup']['restore'], expected)

    async def test_main_requires_token_and_binds_only_loopback(self):
        from unittest.mock import patch
        from arcserve_mcp import server
        with patch('sys.argv', ['arcserve-demo']), patch.dict('os.environ', {'MCP_DEMO_TOKEN': 'dummy-demo-only'}), patch('uvicorn.run') as run:
            server.main()
        self.assertEqual(run.call_args.kwargs, {'host': '127.0.0.1', 'port': 8002, 'access_log': False})
        with patch('sys.argv', ['arcserve-demo']), patch.dict('os.environ', {'MCP_DEMO_TOKEN': ''}), self.assertRaises(ValueError):
            server.main()

    async def test_internal_service_exception_is_not_exposed(self):
        class BrokenSyntheticService(SyntheticService):
            def capabilities(self):
                raise RuntimeError("synthetic-private-internal-detail")

        async with self.client(BrokenSyntheticService()) as session:
            result = await session.call_tool("arcserve_capabilities_get", {})
            self.assertTrue(result.is_error)
            self.assertEqual(result.content[0].text, "Metadata query failed")
            self.assertNotIn("synthetic-private-internal-detail", result.model_dump_json())

    async def test_typed_bounded_pagination_and_exact_service_delegation(self):
        async with self.client() as session:
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            schema = tools["arcserve_udp_nodes_list"].input_schema
            self.assertEqual(schema["properties"]["page_size"]["type"], "integer")
            self.assertEqual(schema["properties"]["page_size"]["minimum"], 1)
            self.assertEqual(schema["properties"]["page_size"]["maximum"], 100)
            self.assertEqual(schema["properties"]["offset"]["maximum"], 1000000)
            self.assertFalse(schema["additionalProperties"])
            for arguments in ({"page_size": 0}, {"page_size": 101},
                              {"offset": -1}, {"offset": 1000001},
                              {"page_size": True}, {"page_size": "10"},
                              {"command": "not-an-operation"}):
                result = await session.call_tool("arcserve_udp_nodes_list", arguments)
                self.assertTrue(result.is_error)
            result = await session.call_tool("arcserve_udp_nodes_list",
                                             {"page_size": 3, "offset": 7})
            self.assertEqual(result.structured_content,
                             {"synthetic": True, "page_size": 3, "offset": 7})
            for name, expected in (("arcserve_backup_jobs_list", "jobs"),
                                   ("arcserve_backup_devices_list", "devices")):
                result = await session.call_tool(name, {})
                self.assertEqual(result.structured_content,
                                 {"synthetic": True, expected: []})

    async def test_private_http_boundary(self):
        import httpx2
        from arcserve_mcp.server import create_app

        app = create_app(SyntheticService(), token="synthetic-test-only")
        async with app.router.lifespan_context(app), httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app),
            base_url="http://127.0.0.1:8002",
        ) as http:
            cases = [
                ({}, 401),
                ({"Authorization": "Bearer wrong"}, 401),
                ({"Authorization": "Basic synthetic-test-only"}, 401),
                ({"Authorization": "Bearer synthetic-test-only",
                  "Host": "attacker.invalid"}, 421),
                ({"Authorization": "Bearer synthetic-test-only",
                  "Origin": "http://127.0.0.1:8002"}, 403),
                ({"Authorization": "Bearer synthetic-test-only",
                  "Origin": "null"}, 403),
            ]
            for headers, expected in cases:
                with self.subTest(headers=list(headers), expected=expected):
                    response = await http.post("/mcp", headers=headers, json={})
                    self.assertEqual(response.status_code, expected)
                    self.assertNotIn("synthetic-test-only", response.text)
            self.assertEqual((await http.post("/mcp")).headers.get(
                "www-authenticate"), "Bearer")

    async def test_empty_token_is_rejected_at_startup(self):
        from arcserve_mcp.server import create_app

        for token in ("", " ", "line\nbreak"):
            with self.subTest(token_length=len(token)):
                with self.assertRaises(ValueError):
                    create_app(SyntheticService(), token=token)

    async def test_discovers_query_and_approved_restore_tools_and_calls_capabilities(self):
        self.assertIsNotNone(importlib.util.find_spec("arcserve_mcp.server"),
                             "HTTP MCP facade must exist")
        async with self.client() as session:
            tools = (await session.list_tools()).tools
            self.assertEqual({tool.name for tool in tools}, {
                "arcserve_capabilities_get", "arcserve_udp_nodes_list",
                "arcserve_backup_jobs_list", "arcserve_backup_devices_list", "arcserve_backup_tape_sessions_list",
                "arcserve_backup_tape_restore_submit", "arcserve_backup_tape_restore_status",
                "arcserve_udp_restore_profiles_list", "arcserve_udp_restore_submit", "arcserve_udp_restore_status",
                "arcserve_udp_recovery_sources_list", "arcserve_udp_recovery_points_list",
                "arcserve_udp_recovery_items_list", "arcserve_udp_restore_selection_submit",
            })
            for tool in tools:
                self.assertEqual(tool.annotations.read_only_hint, tool.name not in {
                    'arcserve_udp_restore_submit', 'arcserve_udp_restore_selection_submit',
                    'arcserve_backup_tape_restore_submit'})
                self.assertFalse(tool.annotations.destructive_hint)
            result = await session.call_tool("arcserve_capabilities_get", {})
            self.assertFalse(result.is_error)
            self.assertEqual(result.structured_content,
                             {"synthetic": True, "mode": "metadata-only"})

    async def test_recovery_real_http_protocol_and_strict_closed_arguments(self):
        async with self.client() as session:
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            self.assertIn('arcserve_udp_recovery_points_list', tools)
            schema = tools['arcserve_udp_recovery_points_list'].input_schema
            self.assertFalse(schema['additionalProperties'])
            self.assertEqual(schema['required'], ['source_id'])
            self.assertEqual(schema['properties']['source_id']['pattern'], r'^[a-z0-9][a-z0-9-]{0,63}$')
            self.assertEqual(schema['properties']['page_size']['maximum'], 100)
            self.assertEqual(schema['properties']['offset']['maximum'], 1000000)
            for arguments in ({}, {'source_id': '../x'}, {'source_id': 'Upper'},
                              {'source_id': 1}, {'source_id': 'x', 'page_size': True},
                              {'source_id': 'x', 'page_size': '10'}, {'source_id': 'x', 'page_size': 101},
                              {'source_id': 'x', 'offset': -1}, {'source_id': 'x', 'offset': False},
                              {'source_id': 'x', 'offset': 1000001}, {'source_id': 'x', 'path': 'x'}):
                self.assertTrue((await session.call_tool('arcserve_udp_recovery_points_list', arguments)).is_error)
            result = await session.call_tool('arcserve_udp_recovery_points_list', {'source_id': 'sample-source'})
            self.assertFalse(result.is_error)
            self.assertEqual(result.structured_content, {'source_id': 'sample-source', 'page_size': 10, 'offset': 0})
            result = await session.call_tool('arcserve_udp_recovery_points_list', {'source_id': 'x', 'page_size': 3, 'offset': 7})
            self.assertEqual(result.structured_content, {'source_id': 'x', 'page_size': 3, 'offset': 7})
            self.assertEqual((await session.call_tool('arcserve_udp_recovery_sources_list', {})).structured_content, {'sources': []})
            self.assertTrue((await session.call_tool('arcserve_udp_recovery_sources_list', {'source_id': 'x'})).is_error)

    async def test_restore_real_http_protocol_and_closed_arguments(self):
        rid='12345678-1234-4234-8234-123456789abc'
        async with self.client() as session:
            for args in ({'profile_id':'one-file','request_id':rid,'overwrite':False},
                         {'profile_id':'one-file','request_id':rid.upper()},
                         {'profile_id':'../x','request_id':rid}):
                self.assertTrue((await session.call_tool('arcserve_udp_restore_submit', args)).is_error)
            result=await session.call_tool('arcserve_udp_restore_submit', {'profile_id':'one-file','request_id':rid})
            self.assertFalse(result.is_error)
            self.assertEqual(result.structured_content['state'], 'outcome_unknown')

    async def test_stdio_actual_entrypoint_initializes_without_bearer_secret(self):
        import sys
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        params=StdioServerParameters(command=sys.executable, args=['-m','arcserve_mcp.server','--stdio'])
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools=(await session.list_tools()).tools
                self.assertEqual(len(tools), 14)
                result=await session.call_tool('arcserve_udp_restore_submit', {'host':'forbidden'})
                self.assertTrue(result.is_error)


if __name__ == "__main__":
    unittest.main()
