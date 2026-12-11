"""The MCP server over real stdio, started the way MCP clients start it (the SDK's stdio_client: pipes, a Job Object).

Regression: tools that load a native module lazily (blender_environment imports build123d/OCP) hung until the client
gave up, because on Windows the DLL's start-up waited behind the stdio reader's pending ReadFile on stdin
(see mcp_server.detach_stdin). Driving the server by hand with every request already in the pipe hid it.
"""
import asyncio
import json
import os
import sys

import pytest

from blender_mcp.state import ROOT

mcp = pytest.importorskip("mcp")
from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402


async def call_tools(calls, timeout):
    env = dict(os.environ, PYTHONPATH=str(ROOT), BLENDER_MCP_WARM="0")  # no standbys: nothing left running after the test
    params = StdioServerParameters(command=sys.executable, args=["-m", "blender_mcp.mcp_server"], cwd=str(ROOT), env=env)
    out = {}
    with open(os.devnull, "w") as errlog:
        async with stdio_client(params, errlog=errlog) as (r, w):
            async with ClientSession(r, w) as session:
                await session.initialize()
                for name, args in calls:
                    res = await asyncio.wait_for(session.call_tool(name, args), timeout)
                    text = res.content[0].text
                    out[name] = json.loads(text) if text.startswith(("{", "[")) else text
    return out


def test_tools_that_load_native_modules_answer_over_stdio():
    out = asyncio.run(call_tools([
        ("query_ifc", {"query": "IfcWall", "path": str(ROOT / "samples" / "small-office.ifc")}),
        ("blender_environment", {}),  # imports build123d (OCP DLLs) inside the server on first use
        ("get_skill", {"name": "ifc-profiles"}),
    ], timeout=150))
    assert out["get_skill"].startswith("> **Note.**")
    assert out["query_ifc"]["matched"] > 0
    env = out["blender_environment"]
    assert env["step_sidecar"].get("build123d"), env["step_sidecar"]
    assert "status" in env["host"]
