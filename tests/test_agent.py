import json

from nisaba import clock, db, records
from nisaba.agent import agent
from nisaba.agent.llm import ScriptedLLM


def call(call_id, name, **args):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def test_tool_loop_records_and_answers(conn):
    cid = agent.new_conversation(conn)
    llm = ScriptedLLM([
        {"reasoning_content": "record it", "tool_calls": [call("c1", "record_irrigation", litres=120,
                                                               occurred_at="2025-03-01T07:00:00")]},
        {"content": "Saved 120 L as event #1."},
    ])
    out = agent.chat(conn, cid, "I watered 120 litres at 7", llm=llm)
    assert out["reply"] == "Saved 120 L as event #1."
    assert out["tools_used"][0]["tool"] == "record_irrigation" and not out["tools_used"][0]["is_error"]
    assert records.list_events(conn, "irrigation")[0]["data"]["litres"] == 120
    # The second request carried the tool result and this turn's reasoning
    second = llm.requests[1]
    assert second[0]["role"] == "system" and "2025-03-01T08:00:00+05:30" in second[1]["content"]
    assert second[-1]["role"] == "tool" and json.loads(second[-1]["content"])["saved"] is True
    assert second[-2]["reasoning_content"] == "record it"


def test_tool_errors_are_returned_not_raised(conn):
    cid = agent.new_conversation(conn)
    llm = ScriptedLLM([
        {"tool_calls": [call("c1", "record_irrigation", litres=-5), call("c2", "no_such_tool")]},
        {"content": "That amount is invalid."},
    ])
    out = agent.chat(conn, cid, "I watered -5 litres", llm=llm)
    assert [t["is_error"] for t in out["tools_used"]] == [True, True]
    assert records.list_events(conn, "irrigation") == []
    logged = conn.execute("SELECT COUNT(*) n FROM tool_calls WHERE is_error = 1").fetchone()["n"]
    assert logged == 2


def test_replayed_tool_call_is_idempotent(conn):
    cid = agent.new_conversation(conn)
    same_call = call("c1", "record_irrigation", litres=30)
    agent.run_tool(conn, cid, same_call)
    agent.run_tool(conn, cid, same_call)
    assert len(records.list_events(conn, "irrigation")) == 1


def test_history_survives_restart_and_each_request_extends_the_last(conn):
    cid = agent.new_conversation(conn)
    first = ScriptedLLM([{"content": "Hi", "reasoning_content": "greet"}])
    agent.chat(conn, cid, "hello", llm=first)
    clock.advance_replay(conn, 6)
    conn.close()
    fresh = db.connect()
    llm = ScriptedLLM([{"content": "Still here"}])
    agent.chat(fresh, cid, "again", llm=llm)
    sent = llm.requests[0]
    assert [m["role"] for m in sent] == ["system", "user", "assistant", "user"]
    assert sent[:2] == first.requests[0]   # the provider's cache only works on an unchanged beginning
    assert sent[2]["reasoning_content"] == "greet"
    assert "Current field time" in sent[3]["content"] and "Current field time" not in sent[0]["content"]
    assert [m["content"] for m in agent.transcript(fresh, cid)] == ["hello", "Hi", "again", "Still here"]
    fresh.close()


def test_argument_validation(conn):
    text, is_error = agent.run_tool(conn, None, call("c9", "estimate_quantity", run_ids=["x"], unit="row"))
    assert is_error and "items must be integer" in json.loads(text)["error"]


def test_provider_outage_is_explained_to_the_grower_and_logged_for_operators(conn, monkeypatch):
    """E.g. HTTP 402, no balance left at the provider: a clear message, no raw response, cause kept in monitoring."""
    import httpx
    import pytest

    from nisaba import monitoring
    from nisaba.agent import agent, llm
    from nisaba.errors import Unavailable

    client = llm.DeepSeekClient(api_key="test")
    client.http = httpx.Client(base_url="http://llm", transport=httpx.MockTransport(
        lambda request: httpx.Response(402, json={"error": {"message": "Insufficient Balance"}})))
    conversation = agent.new_conversation(conn)
    with pytest.raises(Unavailable) as caught:
        agent.chat(conn, conversation, "Merhaba", llm=client)
    assert "Insufficient" not in str(caught.value) and "Tarla haritası" in str(caught.value)
    assert "Insufficient Balance" in monitoring.llm_summary(conn)["last_error"]
