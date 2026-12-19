import os

from mcp.server.fastmcp import FastMCP

from src.tools import service

mcp = FastMCP('ticket-copilot-business', host='0.0.0.0', port=8001, stateless_http=True, json_response=True)
mcp.tool()(service.verify_ticket_identity)
mcp.tool()(service.get_warranty)
mcp.tool()(service.check_stock)
mcp.tool()(service.get_ticket_history)
mcp.tool()(service.create_escalation)


if __name__ == '__main__':
    mcp.run(transport='streamable-http' if os.getenv('MCP_TRANSPORT') == 'http' else 'stdio')
