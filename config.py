"""Settings for CompanyScout. Change values here, not inside the code."""
import os

from dotenv import load_dotenv

load_dotenv()

# Groq model (must support tool calling)
MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")

# Price in US dollars per 1 million tokens.
# Check the current numbers on https://groq.com/pricing and update them here.
PRICE_IN_PER_M = float(os.getenv("PRICE_IN_PER_M", "0.59"))
PRICE_OUT_PER_M = float(os.getenv("PRICE_OUT_PER_M", "0.79"))

MAX_TOOL_ROUNDS = 6      # how many times the Researcher may call tools
MAX_REVISIONS = 2        # how many times you can click "Request changes"
MAX_TOOL_CHARS = 1500    # cut long tool outputs to save tokens