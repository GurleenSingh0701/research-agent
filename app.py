"""CompanyScout - Streamlit UI.  Run:  streamlit run app.py"""
import os
import uuid

import pandas as pd
import streamlit as st

# On Streamlit Cloud the keys live in st.secrets; copy them into env vars
# before LangChain / LangSmith read them.
try:
    for key, value in st.secrets.items():
        if isinstance(value, str):
            os.environ.setdefault(key, value)
except Exception:
    pass

from langgraph.checkpoint.memory import MemorySaver  # noqa: E402

import config  # noqa: E402
from agents import resume_run, start_run  # noqa: E402

st.set_page_config(page_title="CompanyScout", page_icon="🔎", layout="wide")

# ---------- Session state ----------
if "saver" not in st.session_state:
    st.session_state.saver = MemorySaver()       # keeps the paused graph between clicks
for key, default in {"stage": "idle", "state": {}, "thread": "", "company": "", "pending": ""}.items():
    st.session_state.setdefault(key, default)

EXAMPLES = ["Zomato", "Infosys", "Tesla", "Nvidia"]


def set_company(name: str):
    st.session_state.pending = name


def run_research(company: str):
    st.session_state.company = company
    st.session_state.thread = str(uuid.uuid4())
    with st.status(f"Researching {company}...", expanded=True) as status:
        st.write("🕵️ Researcher is calling tools on the MCP server...")
        st.write("📊 Analyst is writing the SWOT...")
        state, waiting = start_run(company, st.session_state.thread, st.session_state.saver)
        status.update(label="Draft ready for your review", state="complete", expanded=False)
    st.session_state.state = state
    st.session_state.stage = "review" if waiting else "done"


def resume(decision: str):
    label = "Writing the final brief..." if decision == "approve" else "Analyst is revising the draft..."
    with st.spinner(label):
        state, waiting = resume_run(decision, st.session_state.thread, st.session_state.saver)
    st.session_state.state = state
    st.session_state.stage = "review" if waiting else "done"


def bullet_list(title: str, items: list):
    st.markdown(f"**{title}**")
    st.markdown("\n".join(f"- {i}" for i in items) if items else "_Not enough data_")


def show_trace(trace: list):
    if not trace:
        return
    with st.expander("📈 Trace: time, tokens and cost per step", expanded=False):
        df = pd.DataFrame(trace)
        st.dataframe(df, width="stretch", hide_index=True)
        c1, c2, c3 = st.columns(3)
        c1.metric("Total time", f"{df['seconds'].sum():.1f} s")
        c2.metric("Total tokens", f"{int(df['input_tokens'].sum() + df['output_tokens'].sum()):,}")
        c3.metric("Total cost", f"${df['cost_usd'].sum():.4f}")
        if os.getenv("LANGSMITH_TRACING", "").lower() == "true":
            st.caption("Full step-by-step traces are also in your LangSmith project.")


# ---------- Header ----------
st.title("🔎 CompanyScout")
st.write(
    "Type a company. A **Researcher** agent calls tools from our own **MCP server**, "
    "an **Analyst** agent writes a SWOT, **you approve it**, then a **Writer** agent makes the final brief."
)

cols = st.columns(len(EXAMPLES))
for col, name in zip(cols, EXAMPLES):
    col.button(name, on_click=set_company, args=(name,), width="stretch")

with st.form("ask"):
    company = st.text_input("Company name", value=st.session_state.pending, placeholder="e.g. Zomato")
    go = st.form_submit_button("Research", type="primary")

if go and company.strip():
    st.session_state.pending = ""
    try:
        run_research(company.strip())
    except Exception as e:
        st.session_state.stage = "idle"
        st.error(f"Something went wrong: {e}")

state = st.session_state.state

# ---------- Review stage ----------
if st.session_state.stage == "review" and state.get("analysis"):
    a = state["analysis"]
    st.subheader(f"Draft analysis: {st.session_state.company}")
    st.info("✋ The agents paused. Approve the draft, or ask for changes before the final brief is written.")
    st.write(a.get("summary", ""))

    nums = a.get("key_numbers", [])
    if nums:
        metric_cols = st.columns(min(len(nums), 4))
        for i, n in enumerate(nums[:4]):
            metric_cols[i].metric(n.get("label", ""), n.get("value", ""))

    s1, s2, s3, s4 = st.columns(4)
    with s1:
        bullet_list("Strengths", a.get("strengths", []))
    with s2:
        bullet_list("Weaknesses", a.get("weaknesses", []))
    with s3:
        bullet_list("Opportunities", a.get("opportunities", []))
    with s4:
        bullet_list("Threats", a.get("threats", []))
    bullet_list("Top risks", a.get("risks", []))

    with st.expander("Research facts the analysis used"):
        st.markdown(state.get("facts", ""))

    revisions = state.get("revisions", 0)
    left, right = st.columns([1, 2])
    with left:
        if st.button("✅ Approve and write brief", type="primary", width="stretch"):
            resume("approve")
            st.rerun()
    with right:
        if revisions < config.MAX_REVISIONS:
            fb = st.text_input("Or request changes", placeholder="e.g. focus more on competition")
            if st.button(f"🔁 Request changes ({config.MAX_REVISIONS - revisions} left)") and fb.strip():
                resume(fb.strip())
                st.rerun()
        else:
            st.caption("Maximum changes reached. Please approve.")

    show_trace(state.get("trace", []))

# ---------- Done stage ----------
if st.session_state.stage == "done" and state.get("brief"):
    st.subheader("📝 Final brief")
    st.markdown(state["brief"])
    st.download_button(
        "Download brief (.md)",
        data=state["brief"],
        file_name=f"{st.session_state.company.replace(' ', '_')}_brief.md",
        mime="text/markdown",
    )
    show_trace(state.get("trace", []))

st.divider()
st.caption("Built with Groq, LangGraph, MCP (FastMCP), Streamlit and LangSmith. Data: DuckDuckGo News, Wikipedia, Yahoo Finance.")