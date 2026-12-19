# 🔎 CompanyScout: Multi-Agent Company Research Assistant

Type a company name, and a team of three AI agents researches it with live tools. You approve the draft, and you get a 1-page business brief: overview, key numbers, SWOT, risks and smart questions to ask, with a source link for every point.

**Live demo:** _add your Streamlit link_ · **Demo video:** _add link_

![CompanyScout screenshot](docs/screenshot.png)

## Results at a glance

| Metric | Result |
|---|---|
| Briefs completed | **10/10** test companies (listed, private and fake) |
| Median time per brief | **13.5 s** (range 9–63 s) |
| Median tokens per brief | **13,455** |
| Median cost per brief | **$0.009** (under ₹1) |
| Cost of the whole 10-company test | **$0.09** |
| Fake company ("Blorpix Ltd") | Reported "not enough information" instead of inventing facts |

## Why I built it

Researching a company before an interview, a sales call or an investment usually means 30–60 minutes of jumping between Google, Wikipedia, news and stock sites. General chatbots answer from memory and can give outdated or made-up facts. CompanyScout collects **fresh, sourced facts with tools**, analyses them like a business analyst, and lets a **human approve** the result before it's final.

## How it works

```mermaid
flowchart LR
    U[You: company name] --> R[Researcher agent]
    R <-->|tool calls| M[(Own MCP server<br/>search_news<br/>company_overview<br/>stock_snapshot)]
    R --> A[Analyst agent<br/>SWOT + numbers]
    A --> H{Human review<br/>graph pauses}
    H -->|request changes, max 2| A
    H -->|approve| W[Writer agent]
    W --> B[1-page brief + download]
```

| Step | Job | Output |
|---|---|---|
| **Researcher** | Calls tools one at a time; must use all 3 before it can stop; searches competitors too | Facts with source URLs |
| **Analyst** | Turns the facts into key numbers, a SWOT, top risks and questions; may only use the Researcher's facts | Pydantic JSON |
| **Human review** | The graph pauses (LangGraph `interrupt`); you approve or ask for changes (max 2) | Approve / feedback |
| **Writer** | Writes the final markdown brief with a Sources list | Brief (.md download) |

## AI engineering concepts used

| Concept | Where |
|---|---|
| **MCP server** (FastMCP) | `mcp_server.py`: 3 tools served over stdio |
| **MCP client** | `langchain-mcp-adapters` loads the tools into LangGraph at runtime |
| **Tool / function calling** | Researcher with `bind_tools` + `ToolNode` loop; `tool_choice="required"` until all 3 tools are used; max 6 rounds |
| **Multi-agent graph** | LangGraph `StateGraph`: Researcher → Analyst → Human review → Writer |
| **Human-in-the-loop** | `interrupt()` + `Command(resume=...)` + `MemorySaver` checkpointer |
| **Structured output** | Pydantic `Analysis` model with validators, Groq JSON mode |
| **Tracing and cost** | LangSmith traces + own trace panel (seconds, tokens, $ per agent step) |
| **Reliability** | Retry on Groq `tool_use_failed`, errors logged in the trace, automatic ticker lookup (e.g. `ZOMATO.NS` → `ETERNAL.NS`) |
| **Grounding** | The Analyst may only use the Researcher's facts; unknown companies return "Not enough information" |
| **Deployment** | Streamlit Community Cloud |

## Evaluation

I ran 10 companies through the full flow, approved each draft, and rated each final brief by hand.

| Company | Type | Brief OK? | Seconds | Tokens | Cost ($) |
|---|---|---|---:|---:|---:|
| Zomato (Eternal) | Listed, India | Yes | 11.05 | 16,952 | 0.0109 |
| Infosys | Listed, India | Yes | 44.98 | 20,077 | 0.0130 |
| TCS | Listed, India | Yes | 62.91 | 19,989 | 0.0129 |
| Reliance | Listed, India | Yes | 29.16 | 13,927 | 0.0090 |
| Nykaa | Listed, India | Yes | 10.72 | 12,983 | 0.0083 |
| Tesla | Listed, US | Yes | 9.16 | 12,368 | 0.0079 |
| Nvidia | Listed, US | Yes | 8.97 | 10,696 | 0.0069 |
| Apple | Listed, US | Yes | 10.18 | 12,025 | 0.0077 |
| Zepto | Private | Yes | 22.12 | 17,347 | 0.0113 |
| Blorpix Ltd | Fake | Yes | 15.91 | 6,363 | 0.0040 |

**What the results show**

- **Fast and cheap:** 7 of 10 briefs finished in under 25 s, at about $0.009 each.
- **Two slow runs:** TCS (63 s) and Infosys (45 s) used the same number of tokens as the others, so the extra time came from API waiting (rate limits or slow search), not from extra agent work.
- **Handles hard cases:** the private company (no stock data) still got a full brief from news and Wikipedia, and the fake company used the fewest tokens and reported "not enough information" instead of making up facts.
- **"Brief OK"** means I checked that the brief was complete, used only sourced facts and had working source links. This is a manual rating, not an automatic score.

## Problems I hit and how I fixed them

| Problem | Cause | Fix |
|---|---|---|
| Groq error "Tool choice is none, but model called a tool" | Tools were removed for the final step, but the chat history still contained tool calls | The final step gets the tool results as plain text |
| Empty SWOT ("Not enough data") | The LLM returned numbers or single strings where the schema expected lists of text | Pydantic validators that accept both |
| Research silently skipped | Groq rejected parallel tool calls, and the error was hidden | One tool call at a time, retry once, errors shown in the trace |
| Researcher stopped after only the news search | The model decided by itself when to stop | All 3 tools are required before it may finish |
| Wrong stock ticker (Zomato renamed to Eternal) | The model guessed the old ticker | The tool searches Yahoo Finance for the correct ticker |

## Run locally

```bash
git clone <your-repo-url> && cd companyscout
python -m venv .venv && .venv\Scripts\activate     # Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env                              # then add your keys
python test_tools.py                                # check the 3 tools
streamlit run app.py
```

- Test the MCP server alone: `mcp dev mcp_server.py` (opens the MCP Inspector).
- Test the agents without the UI: `python agents.py Infosys`.
- Re-run the evaluation: `python test_companies.py`. It pauses for your approval and rating of each brief, then saves metrics to `company_test_results.csv`, full reports to `company_test_results.md`, and one file per company in `company_briefs/`. Run the same command again to continue after a rate limit; `--restart` runs the whole batch again.

## Deploy (Streamlit Community Cloud)

1. Push to GitHub (`.env` is in `.gitignore`).
2. On share.streamlit.io choose **New app**, pick the repo, and set `app.py` as the main file.
3. Under **Advanced settings → Secrets**, paste:
   ```toml
   GROQ_API_KEY = "..."
   LANGSMITH_TRACING = "true"
   LANGSMITH_API_KEY = "..."
   LANGSMITH_PROJECT = "companyscout"
   ```

## Project structure

```
companyscout/
├── app.py                    # Streamlit UI: input, draft review, final brief, trace panel
├── agents.py                 # State, 3 agents, human review, LangGraph graph
├── mcp_server.py             # FastMCP server with 3 tools
├── prompts.py                # System prompts for the agents
├── config.py                 # Model, prices, limits
├── test_tools.py             # Quick tool checks
├── test_companies.py         # 10-company evaluation runner
├── company_test_results.csv  # Evaluation metrics
├── company_briefs/           # One generated brief per test company
├── requirements.txt
└── .env.example
```

## Limits

- Free data sources (DuckDuckGo, Wikipedia, Yahoo Finance) can rate-limit or miss small private companies.
- The evaluation is small (10 companies) and rated by hand.
- Cost uses the per-token prices in `config.py`. Check them against Groq's pricing page.
- Briefs are research aids, not investment advice.

## Tech stack

Python · Groq (Llama 3.3 70B) · LangGraph · LangChain · MCP (FastMCP) · Pydantic · Streamlit · LangSmith · DuckDuckGo · Wikipedia · yfinance

## Author

**Gurleen Singh Bhatia** · [LinkedIn](https://www.linkedin.com/in/gurleen-singh-bhatia) · [GitHub](https://github.com/gurleenSingh0701/) · gurleensingh1608@gmail.com
