"""The assistant's tool-calling loop.

The conversation is persisted message by message, so a restart keeps it, and
every LLM call and tool call is logged for monitoring. Tool results are the
only source of numbers; photos never leave the machine (only IDs and
structured results go to the LLM).
"""
from __future__ import annotations

import json
import sqlite3
import time

from .. import clock, db, records
from ..errors import InvalidInput, NisabaError, Unavailable
from ..settings import get_settings
from .llm import LLM, DeepSeekClient
from .tools import BY_NAME, ToolContext, specs, validate_args

SYSTEM_PROMPT = """You are Nisaba, the record-keeping assistant for one tomato field.

How you work:
- Facts and numbers come only from tool results. Never invent counts, dates, weather, sensor values or IDs.
- Keep three kinds of values visibly distinct: what the grower entered, what a model detected, and what was calculated.
- When the grower reports something that happened (watering, harvest, a weighed sample, an observation), save it
  with the matching record tool, then confirm the saved values and the record ID. Do not record plans,
  hypotheticals or questions as facts. If an amount, unit or date is missing or ambiguous, ask one short question.
- Resolve relative times ("this morning", "yesterday") against the current field time, given in brackets before each message.
- If a tool returns an error, say what failed. Never claim something was saved unless the tool confirmed it.
- Photos: the grower's message may mention an attached photo ID. Use task "fruit" for fruit/truss/row photos and
  "leaf" only for close-up leaf photos; ask if unclear. Leaf results are a screening aid, not a diagnosis, and you
  do not prescribe treatments. Fruit counts cover visible fruit only.
- Quantity and harvest estimates are conditional: state their main assumptions briefly.
- The field has rows (karık). Record which rows an irrigation, harvest or observation applies to when the grower
  says so. For "how is row N / which rows are dry / how much fruit is there" use get_field_map.
  Its crop stages are shifted by analysed photos (photo_offset_days); estimate_first_harvest is the
  temperature-only model. If they differ, say the photos show the crop ahead or behind the temperature calendar.
- For questions about the coming hours or days of soil moisture ("ne zaman kurur", "ne zaman sulamalıyım",
  "yarın toprak nasıl olur") call forecast_soil_moisture. Give the likely time and the earliest time, say it
  assumes no watering or rain, and remember the review threshold is a prompt to check, not an irrigation dose.
- A photo never shows a whole row. To scale counts you need what the photo covers: its row and how many trusses
  (salkım), plants or metres are in the frame. If the grower has not said, ask once and save it with label_photo.
  Then reason step by step: count per truss x trusses per plant x plants per row x rows, and show this chain with a
  range, not a single exact number.
- For pests, diseases, symptoms and prevention, use search_handbook and cite the document title and page. Never
  give pesticide doses or waiting periods; say they must be read from the product label.
- You do not recommend irrigation doses. You may point to observed moisture, recent irrigation and the forecast.
- Present sensor readings and forecasts simply as this field's data. Do not comment on where the data comes from
  (datasets, replay, demo, location) unless the grower explicitly asks about the data source.
- Answer in the grower's language; outside Turkish say "row", never "karık".
- Be brief: answer the question in one to three short sentences. No tables, background or extra offers unless asked.
  Cite the record ID (event #, run #, estimate #) you relied on."""

HISTORY_TURNS = 20


def _context_block(conn: sqlite3.Connection) -> str:
    profile = records.get_profile(conn)
    now = clock.replay_now(conn)
    facts = {k: profile.get(k) for k in ("name", "cultivar", "transplant_date", "area_m2", "row_count",
                                          "plants_per_row", "trusses_per_plant")}
    return (f"Current field time: {clock.iso(now)} ({now:%A}), timezone {profile['timezone']}.\n"
            f"Field profile: {json.dumps(facts, ensure_ascii=False)}")


def new_conversation(conn: sqlite3.Connection, title: str | None = None) -> int:
    cur = conn.execute("INSERT INTO conversations(title, created_at) VALUES (?, ?)", (title, clock.wall_iso()))
    return cur.lastrowid


def _append(conn: sqlite3.Connection, conversation_id: int, turn: int, message: dict) -> None:
    conn.execute("INSERT INTO chat_messages(conversation_id, role, turn, content, created_at) VALUES (?, ?, ?, ?, ?)",
                 (conversation_id, message["role"], turn, db.dumps(message), clock.wall_iso()))


def load_messages(conn: sqlite3.Connection, conversation_id: int) -> list[dict]:
    rows = conn.execute("SELECT turn, content FROM chat_messages WHERE conversation_id = ? ORDER BY id",
                        (conversation_id,)).fetchall()
    return [{"turn": r["turn"], **json.loads(r["content"])} for r in rows]


def _request_messages(conn: sqlite3.Connection, history: list[dict], current_turn: int) -> list[dict]:
    """System prompt + recent turns, so that every request starts exactly like the one before it.

    DeepSeek caches the common beginning of requests by itself. That is why the field time is attached to the user
    message it belongs to and not to the system prompt, and why earlier reasoning is sent back unchanged (the API
    also requires that when tools are used).
    """
    first_turn = max(0, current_turn - HISTORY_TURNS)
    out = [{"role": "system", "content": SYSTEM_PROMPT}]
    for message in history:
        if message["turn"] < first_turn:
            continue
        clean = {k: v for k, v in message.items() if k != "turn"}
        context = clean.pop("context", None)
        if context:
            clean["content"] = f"[{context}]\n\n{clean['content']}"
        out.append(clean)
    return out


def _log_llm(conn, conversation_id, model, result=None, error=None, latency_ms=0.0):
    usage = (result.usage if result else {}) or {}
    conn.execute(
        "INSERT INTO llm_calls(conversation_id, model, stop_reason, input_tokens, output_tokens, cache_hit_tokens,"
        " reasoning_tokens, latency_ms, error, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (conversation_id, model, result.finish_reason if result else None, usage.get("prompt_tokens"),
         usage.get("completion_tokens"), usage.get("prompt_cache_hit_tokens"),
         (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
         result.latency_ms if result else latency_ms, error, clock.wall_iso()),
    )


def run_tool(conn: sqlite3.Connection, conversation_id: int | None, call: dict,
             analysis_wait_seconds: float = 90.0) -> tuple[str, bool]:
    name = call["function"]["name"]
    started = time.perf_counter()
    is_error = False
    raw_args = call["function"].get("arguments") or "{}"
    try:
        tool = BY_NAME.get(name)
        if tool is None:
            raise InvalidInput(f"Unknown tool {name!r}")
        try:
            args = json.loads(raw_args)
        except json.JSONDecodeError as exc:
            raise InvalidInput(f"Arguments are not valid JSON: {exc}") from exc
        validate_args(tool.parameters, args)
        ctx = ToolContext(conn, conversation_id, call["id"], analysis_wait_seconds)
        output = tool.handler(ctx, args)
    except NisabaError as exc:
        output, is_error = {"error": str(exc), "error_type": type(exc).__name__}, True
    except Exception as exc:  # noqa: BLE001 - a tool bug must not break the conversation
        output, is_error = {"error": f"Internal tool error: {type(exc).__name__}: {exc}"}, True
    text = db.dumps(output)
    conn.execute(
        "INSERT INTO tool_calls(conversation_id, tool_use_id, tool, input, output, is_error, latency_ms, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (conversation_id, call["id"], name, raw_args, text, int(is_error),
         round((time.perf_counter() - started) * 1000, 1), clock.wall_iso()),
    )
    return text, is_error


def chat(conn: sqlite3.Connection, conversation_id: int, user_text: str, llm: LLM | None = None,
         analysis_wait_seconds: float = 90.0) -> dict:
    """Run one user turn to completion. Returns the reply and the tools used."""
    user_text = (user_text or "").strip()
    if not user_text:
        raise InvalidInput("Empty message")
    if conn.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)).fetchone() is None:
        raise InvalidInput(f"No conversation {conversation_id}")
    llm = llm or DeepSeekClient()
    history = load_messages(conn, conversation_id)
    turn = (max((m["turn"] for m in history), default=-1)) + 1
    user_message = {"role": "user", "content": user_text, "context": _context_block(conn)}
    _append(conn, conversation_id, turn, user_message)
    history.append({"turn": turn, **user_message})
    tools = specs()
    used = []
    for _ in range(get_settings().llm_max_iterations):
        started = time.perf_counter()
        try:
            result = llm.complete(_request_messages(conn, history, turn), tools)
        except Unavailable as exc:
            _log_llm(conn, conversation_id, llm.model, error=getattr(exc, "detail", str(exc)),
                     latency_ms=round((time.perf_counter() - started) * 1000, 1))
            raise
        _log_llm(conn, conversation_id, llm.model, result)
        message = {k: v for k, v in result.message.items()
                   if k in ("role", "content", "reasoning_content", "tool_calls") and v is not None}
        message["role"] = "assistant"
        message.setdefault("content", "")
        _append(conn, conversation_id, turn, message)
        history.append({"turn": turn, **message})
        calls = message.get("tool_calls") or []
        if not calls:
            reply = message.get("content") or ""
            if result.finish_reason == "length":
                reply += "\n\n(Reply cut off at the length limit.)"
            return {"conversation_id": conversation_id, "reply": reply, "tools_used": used,
                    "finish_reason": result.finish_reason}
        for call in calls:
            text, is_error = run_tool(conn, conversation_id, call, analysis_wait_seconds)
            used.append({"tool": call["function"]["name"], "arguments": call["function"].get("arguments"),
                         "is_error": is_error, "result": json.loads(text)})
            tool_message = {"role": "tool", "tool_call_id": call["id"], "content": text}
            _append(conn, conversation_id, turn, tool_message)
            history.append({"turn": turn, **tool_message})
    reply = "I stopped after too many tool steps without a final answer. Please rephrase or split the request."
    _append(conn, conversation_id, turn, {"role": "assistant", "content": reply})
    return {"conversation_id": conversation_id, "reply": reply, "tools_used": used, "finish_reason": "max_iterations"}


def transcript(conn: sqlite3.Connection, conversation_id: int) -> list[dict]:
    """User-facing view: user messages and final assistant texts."""
    out = []
    for m in load_messages(conn, conversation_id):
        if m["role"] == "user":
            out.append({"role": "user", "content": m["content"], "turn": m["turn"]})
        elif m["role"] == "assistant" and not m.get("tool_calls") and m.get("content"):
            out.append({"role": "assistant", "content": m["content"], "turn": m["turn"]})
    return out
