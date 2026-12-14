"""Optional MCP SDK stdio adapter. No owner database, HTTP, credential output or generic tools."""
import asyncio
import json
import os
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool, TextContent
from .contract import SCHEMAS
from .transport import exchange


async def main():
    port = int(os.environ.pop("BUTLER_PORT"))
    token = os.environ.pop("BUTLER_TOKEN")
    app = Server("cognitive-butler-lab")

    @app.list_tools()
    async def listing():
        return [Tool(name=name, inputSchema=schema, description="Synthetic lab v1. Changes require owner review.")
                for name,schema in SCHEMAS.items()]

    @app.call_tool(validate_input=False)
    async def call(name, arguments):
        try:
            data = await asyncio.to_thread(exchange,port,token,name,arguments)
        except Exception:
            raise ValueError("broker unavailable; inspect receipt before retry") from None
        return [TextContent(type="text",text=json.dumps(data))]

    async with stdio_server() as (reader,writer):
        await app.run(reader,writer,app.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
