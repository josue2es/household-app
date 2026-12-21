"""
What an agent learns when it connects to the MCP server: the server's
instructions and each tool's description. An agent decides what to do from
these texts alone, so they have to keep up with the tools.
"""
import asyncio

import pytest

from app import mcp_server as ms


@pytest.fixture(scope="module")
def tools():
    return asyncio.run(ms.mcp.list_tools())


def test_every_tool_explains_itself(tools):
    assert len(tools) >= 22
    for tool in tools:
        assert tool.description and len(tool.description.split()) >= 8, tool.name


@pytest.mark.parametrize("words", [
    # Health and doses: when to use the tools.
    "get_my_health", "log_dose", "undo_dose", "get_dose_history", "end_treatment",
    "end_ailment", "set_health_hidden", "dose times",
    # The two kinds of key, and what a person's key may do.
    "household's shared key", "hogar_", "user_name", "role's permissions",
    "only admins and managers",
])
def test_the_instructions_cover(words):
    assert words in ms.mcp.instructions


def _words(text: str) -> set[str]:
    return {w.strip('.,;:()"') for w in text.split()}


def test_the_instructions_name_only_real_tools(tools):
    """
    A tool or field renamed or removed must not be left in the instructions:
    each name they use is a tool, one of its arguments, or a field its
    description talks about.
    """
    known = set()
    for t in tools:
        known |= {t.name, *t.input_schema.get("properties", {}), *_words(t.description)}
    mentioned = {w for w in _words(ms.mcp.instructions) if "_" in w.strip("_")}
    assert mentioned <= known, mentioned - known


@pytest.mark.parametrize("name", ["add_task", "delete_task"])
def test_task_management_says_who_may_do_it(tools, name):
    tool = next(t for t in tools if t.name == name)
    assert "only admins and managers" in " ".join(tool.description.split())
