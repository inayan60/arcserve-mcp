"""Offline laboratory MCP facade with metadata and bounded restore contracts."""
from secrets import compare_digest
from typing import Annotated, Literal

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field
from starlette.responses import PlainTextResponse
from .transport import IntegrationError


class _MetadataServer(MCPServer):
    """Forbid undeclared arguments as well as publishing closed schemas."""

    async def list_tools(self):
        tools = await super().list_tools()
        for tool in tools:
            tool.input_schema["additionalProperties"] = False
        return tools

    async def call_tool(self, name, arguments, context=None):
        allowed = ({"profile_id", "request_id"} if name in {"arcserve_udp_restore_submit", "arcserve_backup_tape_restore_submit"} else
                   {'source_id', 'session_id', 'sub_session_id', 'parent_id', 'item_id', 'request_id', 'destination_id', 'offset'} if name == 'arcserve_udp_restore_selection_submit' else
                   {'source_id', 'session_id', 'sub_session_id', 'parent_id', 'page_size', 'offset'} if name == 'arcserve_udp_recovery_items_list' else
                   {"request_id"} if name in {"arcserve_udp_restore_status", "arcserve_backup_tape_restore_status"} else
                   {"source_id", "page_size", "offset"} if name == "arcserve_udp_recovery_points_list" else
                   {"tape_id"} if name == "arcserve_backup_tape_sessions_list" else
                   {"page_size", "offset"} if name == "arcserve_udp_nodes_list" else set())
        if set(arguments) - allowed:
            return CallToolResult(is_error=True, content=[
                TextContent(type="text", text="Invalid tool arguments")])
        try:
            return await super().call_tool(name, arguments, context)
        except Exception as error:
            allowed_codes = {'busy', 'disabled', 'blocked', 'not_configured', 'outcome_unknown',
                             'timeout', 'native_error', 'soap_fault', 'permission_denied',
                             'authentication_failed', 'tls_validation_failed', 'contract_unverified',
                             'transport_error', 'parse_error', 'output_limit', 'invalid_request', 'operation_not_allowed'}
            # MCP 2 wraps tool exceptions in UnexpectedToolError. Inspect types
            # along its bounded cause chain, never render the chain or messages.
            for _ in range(5):
                if isinstance(error, IntegrationError):
                    code = error.code if error.code in allowed_codes else 'internal_error'
                    return CallToolResult(is_error=True, content=[
                        TextContent(type='text', text='Metadata query failed: ' + code)],
                        structured_content={'error': {'code': code, 'message': 'Metadata query failed'}})
                error = error.__cause__
                if error is None:
                    break
            # Never expose exception messages or SDK exception chains to clients/logs.
            return CallToolResult(is_error=True, content=[
                TextContent(type="text", text="Metadata query failed")])


class _PrivateBoundary:
    """Private bearer authentication, not an OAuth authorization server."""

    def __init__(self, app, token: str, allowed_host: str):
        self.app = app
        self.expected = ("Bearer " + token).encode("ascii")
        self.allowed_host = allowed_host.encode("ascii")

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = scope.get("headers", [])
        hosts = [v for k, v in headers if k.lower() == b"host"]
        origins = [v for k, v in headers if k.lower() == b"origin"]
        auth = [v for k, v in headers if k.lower() == b"authorization"]
        if hosts != [self.allowed_host]:
            response = PlainTextResponse("Invalid host", status_code=421)
        elif any(origins):
            response = PlainTextResponse("Origin not allowed", status_code=403)
        elif len(auth) != 1 or not compare_digest(auth[0], self.expected):
            response = PlainTextResponse("Unauthorized", status_code=401,
                                         headers={"WWW-Authenticate": "Bearer"})
        else:
            await self.app(scope, receive, send)
            return
        await response(scope, receive, send)


def create_server(service):
    """One identical tool surface for bearer HTTP and SSH-authenticated stdio."""
    server = _MetadataServer("arcserve", log_level="CRITICAL")
    annotations = ToolAnnotations(read_only_hint=True, destructive_hint=False,
                                  idempotent_hint=True, open_world_hint=True)

    @server.tool(annotations=annotations, structured_output=True)
    def arcserve_capabilities_get() -> dict[str, object]:
        """Read supported metadata operations and their availability."""
        return service.capabilities()

    @server.tool(annotations=annotations, structured_output=True)
    def arcserve_udp_nodes_list(
        page_size: Annotated[int, Field(strict=True, ge=1, le=100)] = 10,
        offset: Annotated[int, Field(strict=True, ge=0, le=1000000)] = 0,
    ) -> dict[str, object]:
        """Read one page of UDP node metadata."""
        return service.udp_nodes_list(page_size=page_size, offset=offset)

    @server.tool(annotations=annotations, structured_output=True)
    def arcserve_udp_recovery_sources_list() -> dict[str, object]:
        """List backend-allowlisted recovery sources without credentials or paths."""
        return service.udp_recovery_sources_list()

    @server.tool(annotations=annotations, structured_output=True)
    def arcserve_udp_recovery_points_list(
        source_id: Annotated[str, Field(strict=True, pattern=r'^[a-z0-9][a-z0-9-]{0,63}$')],
        page_size: Annotated[int, Field(strict=True, ge=1, le=100)] = 10,
        offset: Annotated[int, Field(strict=True, ge=0, le=1000000)] = 0,
    ) -> dict[str, object]:
        """Read one bounded page of recovery points for an allowlisted source."""
        return service.udp_recovery_points_list(source_id, page_size=page_size, offset=offset)

    @server.tool(annotations=annotations, structured_output=True)
    def arcserve_backup_jobs_list() -> dict[str, object]:
        """Read Backup job metadata without changing jobs."""
        return service.backup_jobs_list()

    @server.tool(annotations=annotations, structured_output=True)
    def arcserve_backup_tape_sessions_list(
        tape_id: Annotated[str, Field(strict=True, pattern=r'^[A-Fa-f0-9]{1,16}(?::[0-9]{1,10})?$')],
    ) -> dict[str, object]:
        """Read catalog session identities for known media, without moving or reading a tape."""
        return service.backup_tape_sessions_list(tape_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False,
                 idempotent_hint=True, open_world_hint=True), structured_output=True)
    def arcserve_backup_tape_restore_submit(
        profile_id: Annotated[str, Field(strict=True, pattern=r'^[a-z0-9][a-z0-9-]{0,63}$')],
        request_id: Annotated[str, Field(strict=True, pattern=r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')],
    ) -> dict[str, object]:
        """Submit one backend-approved tape file restore per UUID. On unknown outcome, check status; do not resubmit."""
        return service.backup_tape_restore_submit(profile_id, request_id)

    @server.tool(annotations=annotations, structured_output=True)
    def arcserve_backup_tape_restore_status(
        request_id: Annotated[str, Field(strict=True, pattern=r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')],
    ) -> dict[str, object]:
        """Reconcile only this tape restore journal by UUID, not by native queue job number."""
        return service.backup_tape_restore_status(request_id)

    @server.tool(annotations=annotations, structured_output=True)
    def arcserve_udp_recovery_items_list(
        source_id: Annotated[str, Field(strict=True, pattern=r'^[a-z0-9][a-z0-9-]{0,63}$')],
        session_id: Annotated[int, Field(strict=True, ge=1, le=2147483647)],
        sub_session_id: Annotated[int, Field(strict=True, ge=1, le=2147483647)],
        parent_id: Annotated[int, Field(strict=True, ge=-1, le=9223372036854775807)] = -1,
        page_size: Annotated[int, Field(strict=True, ge=1, le=100)] = 10,
        offset: Annotated[int, Field(strict=True, ge=0, le=1000000)] = 0,
    ) -> dict[str, object]:
        """Browse existing catalog only; directories are navigable, never submitted for restore."""
        return service.udp_recovery_items_list(source_id, session_id, sub_session_id,
                                               parent_id=parent_id, page_size=page_size, offset=offset)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False,
                 idempotent_hint=True, open_world_hint=True), structured_output=True)
    def arcserve_udp_restore_selection_submit(
        source_id: Annotated[str, Field(strict=True, pattern=r'^[a-z0-9][a-z0-9-]{0,63}$')],
        session_id: Annotated[int, Field(strict=True, ge=1, le=2147483647)],
        sub_session_id: Annotated[int, Field(strict=True, ge=1, le=2147483647)],
        parent_id: Annotated[int, Field(strict=True, ge=-1, le=9223372036854775807)],
        item_id: Annotated[int, Field(strict=True, ge=0, le=9223372036854775807)],
        request_id: Annotated[str, Field(strict=True, pattern=r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')],
        destination_id: Literal['demo-private-files'] = 'demo-private-files',
        offset: Annotated[int, Field(strict=True, ge=0, le=1000000)] = 0,
    ) -> dict[str, object]:
        """Restore one catalog-selected file (max 64 MiB), without overwrite; bind UUID to exact selection."""
        return service.udp_restore_selection_submit(source_id, session_id, sub_session_id, parent_id,
            item_id, request_id, destination_id=destination_id, offset=offset)

    @server.tool(annotations=annotations, structured_output=True)
    def arcserve_backup_devices_list() -> dict[str, object]:
        """Read Backup device metadata without moving media."""
        return service.backup_devices_list()

    @server.tool(annotations=annotations, structured_output=True)
    def arcserve_udp_restore_profiles_list() -> dict[str, object]:
        """List backend-approved exact single-file restore profiles."""
        return service.udp_restore_profiles_list()

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False,
                 idempotent_hint=True, open_world_hint=True), structured_output=True)
    def arcserve_udp_restore_submit(
        profile_id: Annotated[str, Field(strict=True, pattern=r'^[a-z0-9][a-z0-9-]{0,63}$')],
        request_id: Annotated[str, Field(strict=True, pattern=r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')],
    ) -> dict[str, object]:
        """Submit one approved restore once per canonical UUID; never retry unknown outcomes."""
        return service.udp_restore_submit(profile_id, request_id)

    @server.tool(annotations=annotations, structured_output=True)
    def arcserve_udp_restore_status(
        request_id: Annotated[str, Field(strict=True, pattern=r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')],
    ) -> dict[str, object]:
        """Reconcile only the restore journal belonging to this request."""
        return service.udp_restore_status(request_id)
    return server


def create_app(service, token: str, allowed_host="127.0.0.1:8002"):
    """Build the ASGI application around an independent integration service."""
    if not isinstance(token, str) or not token or any(
        ord(char) < 33 or ord(char) > 126 for char in token
    ):
        raise ValueError("A nonempty printable ASCII bearer token is required")
    server = create_server(service)
    app = server.streamable_http_app(
        stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[allowed_host], allowed_origins=[],
        ),
    )
    app.add_middleware(_PrivateBoundary, token=token, allowed_host=allowed_host)
    return app


def main():
    """Run a loopback-only synthetic laboratory endpoint, never a product worker."""
    import os
    import sys
    import uvicorn
    from .demo import DemoTransport
    from .service import IntegrationService

    service = IntegrationService(DemoTransport())
    if sys.argv[1:] == ['--stdio']:
        create_server(service).run(transport='stdio')
        return
    if sys.argv[1:]:
        raise SystemExit('Use --stdio or no arguments for loopback HTTP')
    token = os.environ.get('MCP_DEMO_TOKEN', '')
    app = create_app(service, token=token)
    uvicorn.run(app, host='127.0.0.1', port=8002, access_log=False)


if __name__ == "__main__":
    main()
