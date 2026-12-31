"""Optional MCP SDK bridge for proposal/status only, never owner or receiver APIs."""
import asyncio
from .bridge import main
from ..effect_adapter import MODEL_SCHEMAS

if __name__ == "__main__":
    asyncio.run(main(MODEL_SCHEMAS,"cognitive-effect-proposal-lab"))
