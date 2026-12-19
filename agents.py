"""CompanyScout agents: Researcher -> Analyst -> Human review -> Writer (LangGraph).

The UI only calls two functions:
    start_run(company, thread_id, checkpointer)   -> runs until the human review pause
    resume_run(decision, thread_id, checkpointer) -> "approve" or your feedback text
"""
import asyncio
import json
import operator
import os
import sys
import threading
import time
from typing import Annotated, Optional, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_groq import ChatGroq
from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field, field_validator

import config
from prompts import ANALYST_PROMPT, RESEARCHER_PROMPT, WRITER_PROMPT

REQUIRED_TOOLS = ["company_overview", "search_news", "stock_snapshot"]

SERVER_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_server.py")


# ---------- Data models ----------

class KeyNumber(BaseModel):
    label: str
    value: str

    @field_validator("label", "value", mode="before")
    @classmethod
    def to_text(cls, v):
        # The LLM sometimes returns numbers (1098.9) instead of text: accept both.
        return "" if v is None else str(v)


class Analysis(BaseModel):
    summary: str = ""
    key_numbers: list[KeyNumber] = Field(default_factory=list)
    strengths: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)
    opportunities: list[str] = Field(default_factory=list)
    threats: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    questions_to_ask: list[str] = Field(default_factory=list)

    @field_validator("strengths", "weaknesses", "opportunities", "threats", "risks", "questions_to_ask", mode="before")
    @classmethod
    def to_list(cls, v):
        # Accept "Not enough data" (a string) or [1, 2] instead of a list of strings.
        if v is None:
            return []
        if isinstance(v, str):
            return [v]
        return [str(x) for x in v]

    @field_validator("key_numbers", mode="before")
    @classmethod
    def numbers_to_list(cls, v):
        # Accept {"Market cap": "..."} as well as [{"label": ..., "value": ...}].
        if isinstance(v, dict):
            return [{"label": k, "value": val} for k, val in v.items()]
        return v or []


class ScoutState(TypedDict, total=False):
    company: str
    messages: Annotated[list, add_messages]     # Researcher's chat with the tools
    research_steps: int
    facts: str
    analysis: dict
    feedback: str
    approved: bool
    revisions: int
    brief: str
    trace: Annotated[list, operator.add]         # one row per agent step


# ---------- Helpers ----------

def get_llm(temperature: float = 0) -> ChatGroq:
    return ChatGroq(model=config.MODEL, temperature=temperature, max_retries=2)


def track(agent: str, start: float, message=None, tools: Optional[list] = None) -> dict:
    """One trace row: which agent, how long, how many tokens, cost, tools called."""
    usage = getattr(message, "usage_metadata", None) or {}
    tin, tout = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
    cost = tin * config.PRICE_IN_PER_M / 1e6 + tout * config.PRICE_OUT_PER_M / 1e6
    return {
        "agent": agent,
        "seconds": round(time.time() - start, 2),
        "input_tokens": tin,
        "output_tokens": tout,
        "cost_usd": round(cost, 6),
        "tools": ", ".join(tools or []),
    }


def mcp_client() -> MultiServerMCPClient:
    """Starts our own MCP server (mcp_server.py) as a child process."""
    return MultiServerMCPClient({
        "companyscout": {
            "command": sys.executable,
            "args": [SERVER_PATH],
            "transport": "stdio",
        }
    })


# ---------- Graph ----------

def build_graph(tools, checkpointer):
    tool_node = ToolNode(tools, handle_tool_errors=True)

    async def write_facts_without_tools(state: ScoutState):
        """Final step: give the tool results as plain text (no tool history),
        so the model cannot try to call a tool again."""
        results = "\n\n".join(
            f"[{getattr(m, 'name', 'tool')}] {m.content}"
            for m in state["messages"] if isinstance(m, ToolMessage)
        ) or "No tool results."
        prompt = (
            f"Company: {state['company']}\n\nTool results:\n{results}\n\n"
            "Write the FACTS list now (one fact per line, each with its source URL in brackets). "
            "If there is nothing reliable, reply exactly: NOT ENOUGH INFORMATION"
        )
        return await get_llm().ainvoke([HumanMessage(prompt)])

    async def researcher(state: ScoutState):
        start = time.time()
        steps = state.get("research_steps", 0)
        error = ""
        resp = None
        if steps < config.MAX_TOOL_ROUNDS:
            msgs = [SystemMessage(RESEARCHER_PROMPT)] + state["messages"]
            # Every tool must be used at least once before the Researcher may stop.
            used = {m.name for m in state["messages"] if isinstance(m, ToolMessage)}
            missing = [t for t in REQUIRED_TOOLS if t not in used]
            if missing:
                msgs.append(HumanMessage(f"Before writing the facts you still must call: {', '.join(missing)}."))
            # One tool call at a time is more reliable on Groq.
            model = get_llm().bind_tools(
                tools,
                tool_choice="required" if missing else "auto",
                parallel_tool_calls=False,
            )
            for attempt in range(2):  # Groq's "tool_use_failed" is often random: retry once
                try:
                    resp = await model.ainvoke(msgs)
                    break
                except Exception as e:
                    error = f"{type(e).__name__}: {str(e)[:300]}"
                    print(f"[Researcher] attempt {attempt + 1} failed: {error}", file=sys.stderr)
        if resp is None or (not getattr(resp, "tool_calls", None) and not str(resp.content).strip()):
            resp = await write_facts_without_tools(state)
        called = [tc["name"] for tc in getattr(resp, "tool_calls", [])]
        row = track("Researcher", start, resp, called)
        row["error"] = error
        update = {"messages": [resp], "research_steps": steps + 1, "trace": [row]}
        if not called:
            update["facts"] = resp.content
        return update

    def after_researcher(state: ScoutState):
        last = state["messages"][-1]
        return "tools" if getattr(last, "tool_calls", None) else "analyst"

    async def analyst(state: ScoutState):
        start = time.time()
        fb = state.get("feedback") or ""
        feedback = f"The reviewer asked for these changes, apply them: {fb}" if fb else ""
        prompt = ANALYST_PROMPT.format(company=state["company"], facts=state.get("facts", ""), feedback=feedback)
        llm = get_llm().with_structured_output(Analysis, method="json_mode", include_raw=True)
        out = await llm.ainvoke([HumanMessage(prompt)])
        parsed = out.get("parsed")
        if parsed is None:  # one more try if the json was broken
            out = await llm.ainvoke([HumanMessage(prompt + "\nReturn valid json only, with exactly the keys shown.")])
            parsed = out.get("parsed")
        if parsed is None:
            err = str(out.get("parsing_error"))[:300]
            parsed = Analysis(summary=f"Analysis failed ({err}). Click Request changes to retry.")
        return {"analysis": parsed.model_dump(), "trace": [track("Analyst", start, out.get("raw"))]}

    def human_review(state: ScoutState):
        # The graph stops here until the UI calls resume_run().
        decision = interrupt({"analysis": state["analysis"], "revisions": state.get("revisions", 0)})
        if str(decision).strip().lower() == "approve":
            return {"approved": True, "feedback": ""}
        return {"approved": False, "feedback": str(decision), "revisions": state.get("revisions", 0) + 1}

    def after_review(state: ScoutState):
        if state.get("approved") or state.get("revisions", 0) > config.MAX_REVISIONS:
            return "writer"
        return "analyst"

    async def writer(state: ScoutState):
        start = time.time()
        content = (
            f"Company: {state['company']}\n\n"
            f"Approved analysis (json):\n{json.dumps(state['analysis'], indent=2)}\n\n"
            f"Research facts:\n{state.get('facts', '')}"
        )
        resp = await get_llm(0.2).ainvoke([SystemMessage(WRITER_PROMPT), HumanMessage(content)])
        return {"brief": resp.content, "trace": [track("Writer", start, resp)]}

    g = StateGraph(ScoutState)
    g.add_node("researcher", researcher)
    g.add_node("tools", tool_node)
    g.add_node("analyst", analyst)
    g.add_node("human_review", human_review)
    g.add_node("writer", writer)

    g.add_edge(START, "researcher")
    g.add_conditional_edges("researcher", after_researcher, {"tools": "tools", "analyst": "analyst"})
    g.add_edge("tools", "researcher")
    g.add_edge("analyst", "human_review")
    g.add_conditional_edges("human_review", after_review, {"writer": "writer", "analyst": "analyst"})
    g.add_edge("writer", END)
    return g.compile(checkpointer=checkpointer)


# ---------- What the UI calls ----------

async def _run(payload, thread_id: str, checkpointer):
    tools = await mcp_client().get_tools()
    graph = build_graph(tools, checkpointer)
    cfg = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": 30,
        "run_name": "CompanyScout",
    }
    await graph.ainvoke(payload, cfg)
    snapshot = await graph.aget_state(cfg)
    waiting = "human_review" in (snapshot.next or ())
    return snapshot.values, waiting


# One event loop for the whole app, never closed. asyncio.run() closes its loop
# after each click, and Groq's HTTP client then fails with "Event loop is closed".
_LOOP = asyncio.new_event_loop()
_LOCK = threading.Lock()


def _run_sync(payload, thread_id, checkpointer):
    with _LOCK:
        return _LOOP.run_until_complete(_run(payload, thread_id, checkpointer))


def start_run(company: str, thread_id: str, checkpointer):
    """Runs Researcher + Analyst, then pauses. Returns (state, waiting_for_review)."""
    payload = {
        "company": company,
        "messages": [HumanMessage(f"Research the company: {company}")],
        "research_steps": 0,
        "revisions": 0,
        "trace": [],
    }
    return _run_sync(payload, thread_id, checkpointer)


def resume_run(decision: str, thread_id: str, checkpointer):
    """decision = 'approve' or your feedback text. Returns (state, waiting_for_review)."""
    return _run_sync(Command(resume=decision), thread_id, checkpointer)


if __name__ == "__main__":
    # Quick test without the UI:  python agents.py Infosys
    from langgraph.checkpoint.memory import MemorySaver

    name = sys.argv[1] if len(sys.argv) > 1 else "Infosys"
    saver = MemorySaver()
    state, waiting = start_run(name, "cli-test", saver)
    print(json.dumps(state.get("analysis"), indent=2))
    if waiting:
        state, _ = resume_run("approve", "cli-test", saver)
    print(state.get("brief"))
    for row in state.get("trace", []):
        print(row)