"""Tests with no network or API key: the Claude client and the tools are faked."""

from types import SimpleNamespace as NS

from research_agent import ResearchAgent


def block_text(text):
    return NS(type="text", text=text)


def block_tool(id_, name, input_):
    return NS(type="tool_use", id=id_, name=name, input=input_)


def response(content, stop_reason, tin=100, tout=50):
    return NS(content=content, stop_reason=stop_reason, usage=NS(input_tokens=tin, output_tokens=tout))


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


FAKE_TOOLS = {
    "web_search": lambda query, max_results=5: f"1. Result about {query}\n   URL: https://ex.com",
    "fetch_page": lambda url: f"Content of {url}",
}


def test_full_flow_searches_reads_and_writes():
    client = FakeClient([
        response([block_text("Let me search."), block_tool("t1", "web_search", {"query": "rust vs go"})], "tool_use"),
        response([block_tool("t2", "fetch_page", {"url": "https://ex.com"})], "tool_use"),
        response([block_text("# Report\nRust... [1]\n## Sources\n1. https://ex.com")], "end_turn"),
    ])
    events = []
    agent = ResearchAgent(client=client, tools=FAKE_TOOLS)
    result = agent.run("Rust or Go?", on_event=lambda k, d: events.append(k))

    assert result.report.startswith("# Report")
    assert [s["tool"] for s in result.steps] == ["web_search", "fetch_page"]
    assert result.usage.input_tokens == 300 and result.usage.output_tokens == 150
    assert result.cost_usd is not None and result.cost_usd > 0
    assert "thinking" in events and events[-1] == "done"
    # the tool result goes back to the model with the right id
    last_msgs = client.calls[1]["messages"]
    assert last_msgs[-1]["content"][0]["tool_use_id"] == "t1"


def test_prompt_asks_to_reply_in_the_users_language():
    client = FakeClient([response([block_text("ok")], "end_turn")])
    ResearchAgent(client=client, tools=FAKE_TOOLS).run("hola")
    assert "same language as the user's message" in client.calls[0]["system"]


def test_tool_error_is_returned_to_the_model():
    def boom(url):
        raise RuntimeError("403")

    client = FakeClient([
        response([block_tool("t1", "fetch_page", {"url": "https://x.com"})], "tool_use"),
        response([block_text("# Report")], "end_turn"),
    ])
    agent = ResearchAgent(client=client, tools={**FAKE_TOOLS, "fetch_page": boom})
    result = agent.run("x")
    tool_result = client.calls[1]["messages"][-1]["content"][0]
    assert tool_result["is_error"] is True and "403" in tool_result["content"]
    assert result.steps[0]["error"] is True


def test_step_limit_forces_the_report_without_tools():
    loop = [response([block_tool(f"t{i}", "web_search", {"query": "a"})], "tool_use") for i in range(2)]
    client = FakeClient(loop + [response([block_text("# Partial report")], "end_turn")])
    result = ResearchAgent(client=client, tools=FAKE_TOOLS, max_steps=3).run("x")
    assert result.report == "# Partial report"
    assert "tools" not in client.calls[-1]
    # the wrap-up instruction goes in the same turn as the results (no two user turns in a row)
    last_turn = client.calls[-1]["messages"][-1]
    assert last_turn["role"] == "user" and last_turn["content"][-1]["type"] == "text"
    assert client.calls[-1]["messages"][-2]["role"] == "assistant"


def test_unknown_tool():
    client = FakeClient([
        response([block_tool("t1", "delete_everything", {})], "tool_use"),
        response([block_text("ok")], "end_turn"),
    ])
    ResearchAgent(client=client, tools=FAKE_TOOLS).run("x")
    assert "Unknown tool" in client.calls[1]["messages"][-1]["content"][0]["content"]
