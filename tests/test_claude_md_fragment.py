"""The CLAUDE.md fragment written by `cairn setup` must only tell agents to
call tools the MCP server actually exposes.

Condensed mode is on by default, so most tools are reachable only through
cairn_call. A fragment that says `cairn_profile()` points agents at a tool
that does not exist in their tool list.
"""
import re

import pytest

from cairn.cli import DATA_DIR
from cairn.server.registry import HANDLERS, get_condensed_schemas
from cairn.server.tool_schemas import TOOL_SCHEMAS

FRAGMENT = (DATA_DIR / "claude-md-fragment.md").read_text()
CONDENSED = {s["name"] for s in get_condensed_schemas(TOOL_SCHEMAS)}

# Every inline code span in the fragment, e.g. `cairn_query()`.
CODE_SPANS = re.findall(r"`([^`]+)`", FRAGMENT)
CAIRN_SPANS = [s for s in CODE_SPANS if s.startswith("cairn_")]


def _direct_tool(span: str) -> str:
    return re.match(r"cairn_[a-z_]+", span).group(0)


def test_fragment_mentions_cairn_tools():
    assert CAIRN_SPANS, "fragment has no cairn tool references; regex is wrong"


@pytest.mark.parametrize("span", CAIRN_SPANS)
def test_direct_calls_are_exposed_in_condensed_mode(span):
    tool = _direct_tool(span)
    assert tool in CONDENSED, (
        f"fragment tells agents to call `{span}` directly, but {tool} is not "
        f"exposed in condensed mode ({sorted(CONDENSED)}); route it through cairn_call"
    )


@pytest.mark.parametrize(
    "span",
    [s for s in CAIRN_SPANS if s.startswith("cairn_call(") and "tool='name'" not in s],
)
def test_cairn_call_targets_exist(span):
    m = re.search(r"tool=['\"](cairn_[a-z_]+)['\"]", span)
    assert m, f"cairn_call span without a tool= argument: `{span}`"
    assert m.group(1) in HANDLERS, f"cairn_call target {m.group(1)} has no handler"
