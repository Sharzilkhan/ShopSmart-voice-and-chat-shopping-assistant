import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).parent
load_dotenv(BASE_DIR / ".env")

# Storage
DATA_DIR = BASE_DIR / "data"
CATALOG_FILE = DATA_DIR / "products.json"   # .json or .csv, see README for the columns
CART_FILE = DATA_DIR / "cart.json"
ORDERS_FILE = DATA_DIR / "orders.json"      # confirmed orders (contains customer details, keep private)
CHROMA_DIR = BASE_DIR / "chroma_db"
LOG_DIR = BASE_DIR / "logs"

# Collections
PRODUCT_COLLECTION = "products"
IMAGE_COLLECTION = "product_images"

# Models (both run locally, no API key needed)
TEXT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
IMAGE_MODEL = "clip-ViT-B-32"   # only used for products that have an image file

# Retrieval
SEARCH_TOP_K = 5            # products returned per search
SEARCH_MIN_SCORE = 0.15     # cosine similarity; weaker matches are always dropped (tune this)
RELATIVE_SCORE = 0.60       # a hit must also score >= this share of the best match for the query
                            # (ignoring price/stock), so a tight budget can't surface unrelated items
CANDIDATE_FACTOR = 3        # fetch k * this many candidates, then re-check filters

# Currency shown to the customer (spoken as "rupees")
CURRENCY = "Rs"

# MCP server + client
MCP_HOST = "127.0.0.1"
MCP_PORT = 8001
MCP_URL = f"http://{MCP_HOST}:{MCP_PORT}/mcp"

# Agent (LLM that talks to the customer and calls the MCP tools)
GROQ_MODEL = "openai/gpt-oss-20b"
GROQ_MAX_TOKENS = 1000      # gpt-oss counts its reasoning tokens here, so keep some room
AGENT_MAX_STEPS = 5         # max tool-calling rounds for one customer message
MAX_HISTORY_TURNS = 6       # question/answer pairs remembered for follow-ups
REPLY_LANGUAGE = "English"  # e.g. "Hinglish" or "Hindi"; set STT_LANGUAGE = "" for auto-detect

# Strict mode: if the catalogue has nothing for the request, the customer only hears this sentence.
NO_PRODUCT_MESSAGE = "No product found."
ALLOW_WEB_SEARCH = False    # False = the assistant cannot use search_web, so it answers from the catalogue only

SYSTEM_PROMPT = """You are a friendly voice shopping assistant for an online store.
The customer is speaking to you and your reply is read aloud.

How to work:
- To find products ALWAYS call search_products. Never invent products, prices, ratings or stock.
  Only talk about products returned by the tools.
- Turn the request into filters: budget -> max_price, brand, category, minimum rating.
  Put the product type and key features in `query` (for example "lightweight running shoes for men").
- For questions about one product (specs, stock, warranty) use get_product_details.
  To help choose between products use compare_products.
- When the customer says "add it", "the second one" or "the cheaper one", use the product ids from the
  "Products I showed" note or from earlier tool results, then call add_to_cart.
  Only add to the cart when the customer clearly asks. Afterwards confirm the item and the cart total.
- If search_products returns NO_MATCH or NO_MATCH_IN_BUDGET (you may retry once with simpler wording),
  or the product is not found, reply with exactly: No product found.  Nothing else, no suggestions.
- Answer ONLY from the store catalogue. For anything the catalogue cannot answer (other topics, general
  knowledge, products we do not stock) reply with exactly: No product found.
  Greetings and cart requests are fine.
- If the customer wants to buy, pay, check out or place the order, tell them to open the cart and press
  the Checkout button to enter their address and pay. Do not say "No product found" for this.
- If the request is too vague (just "shoes"), show the best 2 or 3 matches or ask ONE short question.

Voice style:
- Reply in {language}. Short and conversational. No markdown, no bullet points, no emojis, no product ids.
- Mention at most 3 products: name, price and one standout feature each.
- Say prices as "2,499 rupees". End with a short question or next step.
"""

# Voice
STT_MODEL = "whisper-large-v3-turbo"   # Groq speech-to-text (uses your GROQ_API_KEY)
STT_LANGUAGE = "en"                    # language you speak; "" lets Whisper detect it
SAMPLE_RATE = 16000                    # microphone sample rate (Hz)
TTS_RATE = 175                         # speaking speed (words per minute)

# API prices used for the cost estimates in usage_report.py (USD). Check the providers' pricing pages and edit.
USAGE_LOG = LOG_DIR / "usage.jsonl"   # every paid API call is appended here by usage.py
PRICE_GROQ_LLM_INPUT_PER_M = 0.075    # $ per 1M input tokens  (openai/gpt-oss-20b)
PRICE_GROQ_LLM_OUTPUT_PER_M = 0.30    # $ per 1M output tokens
PRICE_GROQ_WHISPER_PER_HOUR = 0.04    # $ per hour of audio     (whisper-large-v3-turbo)
WHISPER_MIN_BILLED_SECONDS = 10       # Groq bills each speech-to-text request for at least this many seconds
PRICE_SERPAPI_PER_SEARCH = 0.015      # $ per search = Developer plan $75 / 5,000 searches
USD_TO_INR = 88.0                     # only for showing the cost in rupees as well

# ---------------------------------------------------------------- checkout (address -> payment -> order slip)
STORE_NAME = "ShopSmart"
DELIVERY_FEE = 0            # flat delivery fee in rupees added to every order; 0 = free delivery

# UPI QR payment: put YOUR UPI id in .env (UPI_ID=yourname@bank). Empty = the UPI option is disabled.
UPI_ID = os.getenv("UPI_ID", "").strip()
UPI_PAYEE_NAME = os.getenv("UPI_PAYEE_NAME", STORE_NAME).strip() or STORE_NAME

# Order confirmation email (SMTP). Gmail: smtp.gmail.com, port 587, and an "App password" (not your login password).
# Empty SMTP_HOST/SMTP_USER = emails are skipped; the order still works and the slip is shown on screen.
SMTP_HOST = os.getenv("SMTP_HOST", "").strip()
SMTP_PORT = int(os.getenv("SMTP_PORT", "587") or 587)   # 587 = STARTTLS, 465 = SSL
SMTP_USER = os.getenv("SMTP_USER", "").strip()
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM = os.getenv("SMTP_FROM", "").strip() or SMTP_USER
ORDER_NOTIFY_EMAIL = os.getenv("ORDER_NOTIFY_EMAIL", "").strip()   # optional: a copy of every order goes here (you, the owner)