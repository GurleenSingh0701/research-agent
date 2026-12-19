"""CompanyScout MCP server: 3 free tools for researching a company.

Run alone to test:  mcp dev mcp_server.py
The agent starts this file itself as a child process (stdio).
Never print() in this file: stdout is used by the MCP protocol.
"""
import json

import wikipedia
import yfinance as yf
from ddgs import DDGS
from mcp.server.fastmcp import FastMCP

MAX_CHARS = 1500

mcp = FastMCP("companyscout-tools")


def _short(data) -> str:
    """Turn a result into JSON text and cut it, so we don't waste tokens."""
    text = json.dumps(data, ensure_ascii=False, default=str)
    return text[:MAX_CHARS]


@mcp.tool()
def search_news(company: str, max_results: int = 5) -> str:
    """Search recent news about a company. Returns title, date, source, url and a short snippet for each article."""
    try:
        results = DDGS().news(f"{company} company", max_results=max_results)
        items = [
            {
                "title": r.get("title"),
                "date": (r.get("date") or "")[:10],
                "source": r.get("source"),
                "url": r.get("url"),
                "snippet": (r.get("body") or "")[:200],
            }
            for r in results
        ]
        if not items:
            return _short({"error": f"No news found for {company}"})
        return _short(items)
    except Exception as e:
        return _short({"error": f"News search unavailable: {e}"})


@mcp.tool()
def company_overview(company: str) -> str:
    """Get a short overview of a company from Wikipedia: what it does, history, headquarters. Returns summary and url."""
    try:
        titles = wikipedia.search(company, results=3)
        if not titles:
            return _short({"error": f"No Wikipedia page found for {company}"})
        for title in titles:
            try:
                page = wikipedia.page(title, auto_suggest=False)
                summary = wikipedia.summary(title, sentences=5, auto_suggest=False)
                return _short({"title": page.title, "summary": summary, "url": page.url})
            except wikipedia.DisambiguationError:
                continue
        return _short({"error": f"Wikipedia page for {company} is ambiguous"})
    except Exception as e:
        return _short({"error": f"Wikipedia unavailable: {e}"})


def _info(ticker: str) -> dict:
    try:
        return yf.Ticker(ticker).info or {}
    except Exception:
        return {}


def _find_ticker(name: str):
    """Find a ticker by company name with Yahoo search. Prefers Indian NSE listings."""
    try:
        quotes = [q for q in yf.Search(name, max_results=8).quotes if q.get("quoteType") == "EQUITY"]
        for q in quotes:
            if q.get("symbol", "").endswith(".NS"):
                return q["symbol"]
        return quotes[0]["symbol"] if quotes else None
    except Exception:
        return None


@mcp.tool()
def stock_snapshot(ticker: str) -> str:
    """Get stock data for a listed company using its Yahoo Finance ticker,
    e.g. 'INFY.NS' or 'ZOMATO.NS' for Indian (NSE) stocks, 'TSLA' or 'NVDA' for US stocks.
    Returns price, currency, market cap, P/E ratio, 52-week high/low and 1-year change."""
    try:
        info = _info(ticker)
        price = info.get("currentPrice") or info.get("regularMarketPrice")
        if price is None:
            # Wrong or old ticker (e.g. ZOMATO.NS -> ETERNAL.NS): search Yahoo for the right one.
            found = _find_ticker(ticker.split(".")[0])
            if found and found != ticker:
                ticker, info = found, _info(found)
                price = info.get("currentPrice") or info.get("regularMarketPrice")
        if price is None:
            return _short({"error": f"'{ticker}' not listed or no price data"})
        change = info.get("52WeekChange")
        return _short({
            "ticker": ticker,
            "name": info.get("longName"),
            "price": price,
            "currency": info.get("currency"),
            "market_cap": info.get("marketCap"),
            "pe_ratio": info.get("trailingPE"),
            "52w_high": info.get("fiftyTwoWeekHigh"),
            "52w_low": info.get("fiftyTwoWeekLow"),
            "1y_change_pct": round(change * 100, 1) if change is not None else None,
            "url": f"https://finance.yahoo.com/quote/{ticker}",
        })
    except Exception as e:
        return _short({"error": f"Stock data unavailable for {ticker}: {e}"})


if __name__ == "__main__":
    mcp.run(transport="stdio")