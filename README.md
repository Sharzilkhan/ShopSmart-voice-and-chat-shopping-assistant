# ShopSmart

A voice and chat shopping assistant. Say or type *"best earbuds under 3000"*, get matching products with photos,
then *"add the second one to my cart"* and check out with cash on delivery or a UPI QR code.

The assistant answers **only from your product catalogue**. If nothing matches, it replies exactly: `No product found.`

**Stack:** FastAPI, RAG (MiniLM embeddings + ChromaDB), MCP tools, Groq (language model and Whisper speech-to-text), Locust.

## Features

- **Chat and voice.** Type, or press the mic (Groq Whisper). Replies can be read aloud by the browser's voice.
- **Catalogue-only answers (RAG).** Search by meaning with filters for price, category, brand, rating and stock.
  Prices and stock are always read from the catalogue file, so a stale index can't show a wrong price.
- **Strict mode.** No match, or nothing inside the budget, gives `No product found.` The bot never invents products.
- **Cart.** Add, change and remove items, by voice or buttons.
- **Checkout.** Address, then cash on delivery or UPI QR, then confirmation. An order slip is shown and emailed.
- **Streaming answers.** `POST /rag/stream` streams tokens and reports time to first token (TTFT).
- **Cost tracking.** `usage_report.py` shows how many API calls were made and what they cost.
- **Load test.** A Locust test for 5 users that measures TTFT.

## Screenshots

| Home | Search results |
|---|---|
| ![Home screen: category sidebar, example questions and the chat box](screenshots/home.png) | ![Search results for "Show me Laptops" with product cards, prices, stock and Add to cart](screenshots/result-1.png) |
| **Payment** | **Order confirmed** |
| ![Payment step: cash on delivery or UPI QR, with the order summary](screenshots/result-2.png) | ![Order confirmed screen with order number, payment status and printable slip](screenshots/result-3.png) |

<!-- DEMO VIDEO: put your link on the line below, then delete the two comment lines around this section.
## Demo video

[Watch the demo](PASTE-YOUR-VIDEO-LINK-HERE)
-->

## How it works

![How ShopSmart works: customer, web app, shopping assistant, shop tools, product search, checkout](docs/architecture-simple.png)

<details>
<summary>Detailed architecture (every file and service; click the image to open it full size)</summary>

[![ShopSmart detailed architecture](docs/architecture-detailed.png)](docs/architecture-detailed.png)

Solid arrows are the main request path. The dashed arrow from `/ask`, `/search` and `/cart*` straight to the MCP server is
the button path (cart and search clicks skip the language model). Dotted arrows record API usage.

</details>

The model turns the customer's words into filters ("under 3000" becomes `max_price=3000`). The MCP tool does the
retrieval. The model then writes a short answer from the real results. If every search comes back empty,
`agent.py` ignores the model's wording and replies `No product found.`

`POST /rag/stream` is a second, simpler path: retrieve, then stream the answer from the model, with timings.
The chat page does not use it yet; Locust and `curl` do.

## Project files

| File | What it does |
|---|---|
| `main.py` | Web app on port 8000: serves the pages and the JSON API |
| `agent.py` | The shopping assistant: tool-calling loop, strict "No product found." rule |
| `mcp_server.py` | Shop tools on port 8001 |
| `rag.py`, `embedder.py`, `vector_store.py` | Search: embeddings, ChromaDB, filters |
| `ingest.py` | Copies `data/products.json` into ChromaDB (only changed products are re-embedded) |
| `catalog.py` | Loads the catalogue, formats prices (`Rs 1,24,999`) |
| `cart.py` | The cart, saved in `data/cart.json` |
| `orders.py`, `emailer.py`, `slip.py` | Checkout: validation, orders, confirmation email, printable slip |
| `rag_pipeline.py`, `rag_routes.py` | Streaming RAG with TTFT timings (`/rag/stream`) |
| `voice.py`, `voice_chat.py` | Speech-to-text, and a terminal version of the bot |
| `usage.py`, `usage_report.py` | Records every paid API call and reports the cost |
| `config.py` | All settings: model, prompt, prices, store name, UPI, email |
| `web/index.html`, `web/checkout.html`, `web/img/` | The front end and the product pictures |
| `loadtest/` | Locust test and an offline server for plumbing checks |
| `test_smoke.py`, `test_checkout.py` | Automatic tests |

## Setup

You need Python 3.10 or newer.

```bash
python -m venv venv
venv\Scripts\activate            # Linux/Mac: source venv/bin/activate
pip install -r requirements.txt
copy .env.example .env           # Linux/Mac: cp .env.example .env
python ingest.py                 # builds the search index from data/products.json (80 products)
```

Open `.env` and set at least `GROQ_API_KEY` (free key at console.groq.com). Never commit `.env`.

| `.env` setting | What it is for |
|---|---|
| `GROQ_API_KEY` | The language model and speech-to-text. Required |
| `UPI_ID`, `UPI_PAYEE_NAME` | Your UPI id for the QR payment option. Empty = UPI disabled, cash on delivery only |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | Order confirmation emails. Gmail needs an App Password. Empty = no email, the order still works |
| `ORDER_NOTIFY_EMAIL` | Optional: a copy of every order is emailed here |
| `SERP_API_KEY` | Only for web search, which is off by default |

## Run

Use two terminals, both in the project folder with the virtual environment active.

```bash
# terminal 1: shop tools (keep running)
python mcp_server.py

# terminal 2: web app
python -m uvicorn main:app --port 8000
```

Open http://localhost:8000. The microphone needs `localhost` or HTTPS.

Terminal-only version: `python voice_chat.py` (type a request, or press Enter to speak).

Try: "cheap wireless earbuds with noise cancelling", "running watch with GPS", "compare the first two",
"add the second one", "what's in my cart?".

Debug search without any model or voice: `python query.py "air fryer" --max-price 6000`

## API

| Endpoint | Purpose |
|---|---|
| `POST /ask` | Natural-language request. Returns the answer, product cards, `cart_changed` and `history` to send back |
| `POST /transcribe` | Audio in, text out (Groq Whisper) |
| `POST /search` | Direct product search, no language model |
| `GET /products`, `GET /config` | Browse the catalogue, categories and currency |
| `GET /cart`, `GET /cart/items`, `POST /cart/add`, `POST /cart/remove` | The cart |
| `POST /rag/stream` | Streaming answer (server-sent events) with timings |
| `POST /checkout/address` | Step 1: validate the address, create a draft order (returns an id and a secret token) |
| `POST /orders/{id}/confirm` | Step 2: choose COD or UPI, confirm, send the email |
| `GET /orders/{id}`, `/orders/{id}/qr.svg`, `/orders/{id}/slip` | Order status, UPI QR, printable slip (all need the order token) |
| `GET /health` | Health check |

```bash
curl -X POST localhost:8000/ask -H "Content-Type: application/json" -d "{\"question\": \"best earbuds under 3000\"}"
```

## Checkout

1. In the cart, press **Checkout** and enter name, email, mobile and address.
2. Choose **cash on delivery** or **UPI QR**. For UPI, scan the QR for the exact amount and enter the 12-digit
   UPI reference (UTR).
3. The order is confirmed, saved in `data/orders.json`, and the slip is shown and emailed.

Prices always come from the catalogue, never from the browser. Stock and prices are checked again at confirmation.
Confirming twice never creates a second order or a second email.

**A UPI payment is not verified automatically.** The slip marks it as paid by the customer's word. Check your UPI app
before you ship.

## Your own catalogue

Replace `data/products.json` (or set `CATALOG_FILE` in `config.py` to a `.csv`), then run `python ingest.py`.

Required fields: `id`, `name`, `category`, `price`. Optional: `brand`, `mrp`, `rating`, `reviews`, `stock`,
`description`, `specs`, `tags`, `image`.

For images, save a picture as `web/img/<id>.png` and set `"image": "/static/img/<id>.png"`. The pictures in this
repository are drawn illustrations; replace them with real photos. Images under `/static/` are shown in the page
but are not embedded with CLIP; picture-based search needs `image` to be a file path relative to `data/`.

CSV: `specs` as `RAM: 8GB; Storage: 128GB`, `tags` as `wireless|bluetooth`.

Search quality depends on the words in `name`, `description`, `specs` and `tags`. Put the words customers say there.

## Tuning (`config.py`)

- `SEARCH_MIN_SCORE`, `RELATIVE_SCORE`: how strict "relevant" is. Lower them if good products are missing, raise them
  if unrelated ones appear.
- `SYSTEM_PROMPT`: the assistant's behaviour and voice style.
- `GROQ_MODEL`, `GROQ_MAX_TOKENS`, `AGENT_MAX_STEPS`: the model, reply length, and tool rounds per message.
- `REPLY_LANGUAGE`, `STT_LANGUAGE`: for example `"Hinglish"` and `""` (auto-detect).
- `STORE_NAME`, `CURRENCY`, `DELIVERY_FEE`: shown to customers.
- `ALLOW_WEB_SEARCH`: `False` by default. The assistant then answers from the catalogue only.

## API calls and cost

Every paid call is saved to `logs/usage.jsonl`.

```bash
python usage_report.py                 # everything so far
python usage_report.py --minutes 5     # just the last 5 minutes
python usage_report.py --days 7 --by-day
python usage_report.py --json
```

It shows calls, tokens, audio seconds and the estimated cost in dollars and rupees, plus the average per customer
message. Prices are in `config.py` (`PRICE_*`, `USD_TO_INR`). They are estimates: check Groq's pricing page and use
its dashboard for the real bill. Local embeddings, ChromaDB, offline speech and email are free and not counted.

Calls made through `/rag/stream` are not recorded yet.

## Tests

```bash
python test_smoke.py       # whole stack offline: ChromaDB, MCP, FastAPI, voice loop, usage log
python test_checkout.py    # address validation, orders, UPI, email, slip
```

Both use a fake embedder and a scripted model, so they need no downloads and no API keys.

## Load test (5 users, time to first token)

```bash
pip install locust
python -m uvicorn main:app --port 8000        # with GROQ_API_KEY set
locust -f loadtest/locustfile.py --headless -u 5 -r 5 -t 60s --host http://127.0.0.1:8000 --csv loadtest/results
```

The table reports client TTFT, server TTFT, retrieval time, model TTFT and total stream time.

On Groq's free tier, 5 users quickly hit the tokens-per-minute limit and many requests fail with HTTP 429. Those runs
measure the rate limit, not your app. For plumbing checks without a key, run `python loadtest/offline_app.py`, which uses a fake
embedder and a simulated model.

## Known limits

- **One shared cart** for the whole store (`data/cart.json`). For real users it must be keyed by user or session.
- **UPI is not verified automatically** (see Checkout).
- **No login.** `/ask` and `/transcribe` are open and cost API credits. Add rate limiting before putting this on the internet.
- **Customer details** (name, phone, address) are stored in plain text in `data/orders.json`.
- **`/rag/stream` can show items over the budget** when nothing fits. The chat path (`/ask`) is strict.
- **Groq free tier** limits (8,000 tokens per minute on the default model) cause errors under load.