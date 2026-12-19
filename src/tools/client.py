import json
import os
import sys
from contextlib import AsyncExitStack
from datetime import timedelta

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client

from src.settings import ROOT, config, db_path


def _mcp_date_env():
    # A blank override keeps the long-lived worker on its local business clock.
    import os

    return {
        'BUSINESS_DATE': os.getenv('BUSINESS_DATE', ''),
        'BUSINESS_TIMEZONE': os.getenv('BUSINESS_TIMEZONE') or 'Asia/Shanghai',
    }

READ_TOOLS = {'get_warranty': 'serial', 'check_stock': 'part_id', 'get_ticket_history': 'customer_id'}


class ToolGateway:
    async def __aenter__(self):
        self.stack = AsyncExitStack()
        await self.stack.__aenter__()
        try:
            if os.getenv('MCP_TRANSPORT', 'stdio') == 'http':
                streams = await self.stack.enter_async_context(streamablehttp_client(os.getenv('MCP_URL', 'http://localhost:8001/mcp')))
            else:
                # Subprocess does not receive LLM or review credentials.
                streams = await self.stack.enter_async_context(stdio_client(StdioServerParameters(
                    command=sys.executable, args=['-m', 'src.tools.server'], cwd=str(ROOT),
                    env={'PYTHONPATH': str(ROOT), 'BUSINESS_DB': str(db_path()), **_mcp_date_env(),
                         'MCP_TRANSPORT': 'stdio', 'COPILOT_LOAD_DOTENV': '0'})))
            self.session = await self.stack.enter_async_context(ClientSession(
                streams[0], streams[1], read_timeout_seconds=timedelta(seconds=config()['tools']['timeout_seconds'])))
            await self.session.initialize()
            return self
        except BaseException:
            await self.stack.aclose()
            raise

    async def __aexit__(self, *args):
        return await self.stack.__aexit__(*args)

    async def _invoke(self, name, arguments):
        result = await self.session.call_tool(name, arguments)
        if result.isError:
            raise RuntimeError(f'MCP tool failed: {name}')
        if result.structuredContent:
            return result.structuredContent
        return json.loads(''.join(c.text for c in result.content if c.type == 'text'))

    async def verify_identity(self, product_id, serial, customer_id):
        """Perform a minimal identity preflight; never return business-record details."""
        result = await self._invoke('verify_ticket_identity', {
            'product_id': product_id,
            'serial': serial,
            'customer_id': customer_id,
        })
        if not isinstance(result, dict) or type(result.get('matched')) is not bool:
            raise RuntimeError('Invalid identity verification response')
        return {'matched': result['matched']}

    async def read(self, name, arguments):
        if name not in READ_TOOLS or set(arguments) != {READ_TOOLS[name]}:
            raise PermissionError('Agent may invoke only allowlisted read-only tools with exact parameters.')
        return await self._invoke(name, arguments)

    async def execute_approved_escalation(self, ticket_id, reason):
        return await self._invoke('create_escalation', {'ticket_id': ticket_id, 'reason': reason})
