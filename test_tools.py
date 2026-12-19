"""Quick check that each MCP tool returns data. Run:  python test_tools.py"""
from mcp_server import company_overview, search_news, stock_snapshot

print("NEWS:", search_news("Infosys", 3)[:400], "\n")
print("OVERVIEW:", company_overview("Infosys")[:400], "\n")
print("STOCK:", stock_snapshot("INFY.NS")[:400], "\n")
print("NOT LISTED:", stock_snapshot("BLORPIX.NS"))
