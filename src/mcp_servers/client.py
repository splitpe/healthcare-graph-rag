"""MCP client hub: connects the LangGraph agent to the three MCP servers through the real
MCP protocol (in-memory transport, no subprocess per call) and exposes them as LangChain
tools via langchain-mcp-adapters. Falls back to direct function calls if the hub is not
started (unit tests / scripts)."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import AsyncExitStack

from . import azure_cosmos_graph, clinical_terminology, telemetry_store

log = logging.getLogger(__name__)
SERVERS = {"clinical": clinical_terminology, "graph": azure_cosmos_graph, "telemetry": telemetry_store}
MCP_TIMEOUT_S = 2.0


class MCPHub:
    def __init__(self):
        self._stack: AsyncExitStack | None = None
        self.sessions: dict = {}
        self.tools: dict = {}          # LangChain tools from langchain-mcp-adapters
        self.timeouts = 0
        self.calls = 0
        self.last_error: str | None = None

    async def start(self) -> None:
        from mcp.shared.memory import create_connected_server_and_client_session
        from langchain_mcp_adapters.tools import load_mcp_tools
        self._stack = AsyncExitStack()
        for name, mod in SERVERS.items():
            sess = await self._stack.enter_async_context(create_connected_server_and_client_session(mod.mcp._mcp_server))
            self.sessions[name] = sess
            for t in await load_mcp_tools(sess):
                self.tools[t.name] = (name, t)
        log.info("MCP hub ready: %s", sorted(self.tools))

    async def stop(self) -> None:
        if self._stack:
            await self._stack.aclose()
        self._stack, self.sessions, self.tools = None, {}, {}

    async def call(self, tool: str, **args):
        """Invoke an MCP tool; returns parsed JSON dict. Raises TimeoutError on MCP timeout."""
        self.calls += 1
        if tool in self.tools:
            _, t = self.tools[tool]
            try:
                res = await asyncio.wait_for(t.ainvoke(args), MCP_TIMEOUT_S)
            except asyncio.TimeoutError:
                self.timeouts += 1
                raise
            except Exception as e:  # session broken under load -> degrade to direct in-process call
                self.last_error = repr(e)
                return await self._direct(tool, args)
            return _parse(res)
        return await self._direct(tool, args)

    async def _direct(self, tool: str, args: dict):
        for mod in SERVERS.values():
            fn = getattr(mod, tool, None)
            if fn and hasattr(mod, "mcp"):
                return await asyncio.to_thread(fn, **args)
        raise KeyError(tool)


def _parse(res):
    """langchain-mcp-adapters returns text blocks / content+artifact; normalise to dict."""
    if isinstance(res, tuple):
        res = res[0]
    if isinstance(res, dict):
        return res
    if isinstance(res, list):
        txt = "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in res)
    else:
        txt = str(res)
    try:
        return json.loads(txt)
    except Exception:  # noqa: BLE001
        return {"raw": txt}


hub = MCPHub()
