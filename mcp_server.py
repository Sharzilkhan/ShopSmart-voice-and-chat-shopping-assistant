"""MCP server (port 8001) - the shop's tools, built on the RAG retrieval in rag.py.

  1. search_products      : semantic product search with price / category / brand / rating filters (RAG)
  2. get_product_details  : full details of one product
  3. compare_products     : side-by-side comparison of 2-4 products
  4. add_to_cart          : add a product to the cart
  5. view_cart            : show cart items and total
  6. remove_from_cart     : remove (or reduce) a product in the cart
  7. search_web           : SerpAPI web search (reviews, products we don't stock, price checks)

Run:  python mcp_server.py      ->  http://127.0.0.1:8001/mcp
"""
import os

import requests
from mcp.server.fastmcp import FastMCP

import cart
from catalog import (
    categories, find_products, format_price, load_products, product_detail, product_line,
)
from config import MCP_HOST, MCP_PORT, SEARCH_TOP_K
from rag import retrieve
from usage import record

mcp = FastMCP("shop-server", host=MCP_HOST, port=MCP_PORT)


def _one(ref: str) -> tuple[dict | None, str]:
    """Resolve an id or name to exactly one product, or explain why not."""
    matches = find_products(ref)
    if len(matches) == 1:
        return matches[0], ""
    if not matches:
        return None, f"NOT_FOUND: no product matches '{ref}'. Use search_products to find the right one."
    names = "; ".join(f"[{p['id']}] {p['name']}" for p in matches[:5])
    return None, f"AMBIGUOUS: '{ref}' matches several products: {names}. Ask which one."


# ---------------- Tool 1: search_products (RAG) ----------------
@mcp.tool(
    description=(
        "Search the store catalogue. Use for ANY request to find, show or recommend products. "
        "`query` = what the customer wants (type + features, e.g. 'noise cancelling wireless earbuds'). "
        "Optional filters (leave out or use 0/'' when not mentioned): max_price / min_price in rupees, "
        f"category (one of: {', '.join(categories())}), brand, min_rating (0-5). "
        "Out-of-stock items are hidden unless in_stock_only=false. Returns NO_MATCH when nothing fits."
    )
)
def search_products(
    query: str,
    max_price: float = 0,
    min_price: float = 0,
    category: str = "",
    brand: str = "",
    min_rating: float = 0,
    in_stock_only: bool = True,
    limit: int = SEARCH_TOP_K,
) -> str:
    try:
        r = retrieve(query, max_price, min_price, category, brand, min_rating, in_stock_only,
                     k=max(1, min(int(limit), 8)))
    except RuntimeError as e:
        return f"Error: {e}"

    f = r["filters"]
    applied = [f"query '{r['query']}'"]
    if f["max_price"]:
        applied.append(f"max price {format_price(f['max_price'])}")
    if f["min_price"]:
        applied.append(f"min price {format_price(f['min_price'])}")
    for key in ("category", "brand"):
        if f[key]:
            applied.append(f"{key} {f[key]}")
    if f["min_rating"]:
        applied.append(f"rating >= {f['min_rating']}")
    header = "Filters: " + ", ".join(applied)

    if not r["products"]:
        ignored = [n for n, given in (("category", category), ("brand", brand)) if given and not f[n]]
        hint = f" (unknown {', '.join(ignored)} ignored)" if ignored else ""
        return f"NO_MATCH. {header}{hint}. Categories we sell: {', '.join(categories())}."

    lines = [product_line(p, i) for i, p in enumerate(r["products"], 1)]
    top = r["products"][0]["description"]
    if r["relaxed"] == "price":
        return (f"NO_MATCH_IN_BUDGET. {header}. Nothing matches that price. "
                "Closest products WITHOUT the price limit:\n" + "\n".join(lines))
    return f"{header}\nFound {len(lines)} product(s):\n" + "\n".join(lines) + f"\nTop match: {top}"


# ---------------- Tool 2: get_product_details ----------------
@mcp.tool()
def get_product_details(product_id: str) -> str:
    """Full details (price, MRP, rating, stock, description, specs) of one product. Accepts an id like 'P012' or the product name."""
    p, err = _one(product_id)
    return product_detail(p) if p else err


# ---------------- Tool 3: compare_products ----------------
@mcp.tool()
def compare_products(product_ids: list[str]) -> str:
    """Compare 2 to 4 products side by side (price, rating, stock, specs). Pass product ids like ['P011', 'P013']."""
    if not 2 <= len(product_ids) <= 4:
        return "Error: give between 2 and 4 product ids."
    items = []
    for ref in product_ids:
        p, err = _one(ref)
        if not p:
            return err
        items.append(p)

    blocks = []
    for p in items:
        specs = "; ".join(f"{k}: {v}" for k, v in p["specs"].items())
        blocks.append(f"{product_line(p)}\n   {specs}")
    cheapest = min(items, key=lambda p: p["price"])
    best = max(items, key=lambda p: (p["rating"], p["reviews"]))
    return (
        "\n".join(blocks)
        + f"\nCheapest: {cheapest['name']} ({format_price(cheapest['price'])})."
        + f"\nHighest rated: {best['name']} ({best['rating']} stars)."
    )


# ---------------- Tools 4-6: cart ----------------
@mcp.tool()
def add_to_cart(product_id: str, quantity: int = 1) -> str:
    """Add a product to the customer's cart. Only call when the customer clearly asks to add/buy it."""
    p, err = _one(product_id)
    return cart.add(p["id"], quantity) if p else err


@mcp.tool()
def view_cart() -> str:
    """Show everything in the cart with the total price."""
    return cart.summary()


@mcp.tool()
def remove_from_cart(product_id: str, quantity: int = 0) -> str:
    """Remove a product from the cart. quantity=0 removes it completely; use product_id 'all' to empty the cart."""
    if product_id.strip().lower() == "all":
        return cart.clear()
    p, err = _one(product_id)
    return cart.remove(p["id"], quantity) if p else err


# ---------------- Tool 7: search_web (SerpAPI) ----------------
@mcp.tool()
def search_web(query: str) -> str:
    """Web search (SerpAPI) for things the catalogue cannot answer: outside reviews, products we don't stock, market price checks."""
    serp_key = os.getenv("SERP_API_KEY")
    if not serp_key:
        return "Error: SERP_API_KEY is not set in .env."

    try:
        r = requests.get(
            "https://serpapi.com/search.json",
            params={"q": query, "api_key": serp_key, "num": 5},
            timeout=20,
        )
        r.raise_for_status()
        record("serpapi", query=query)
        results = r.json().get("organic_results", [])[:4]
    except Exception as e:
        # the exception text contains the URL (and API key), so only show the type
        return f"Error: SerpAPI call failed ({type(e).__name__}). Check the key and internet."

    if not results:
        return "NO_WEB_RESULTS"
    return "WEB RESULTS (not from our catalogue):\n" + "\n".join(
        f"- {x.get('title')}: {x.get('snippet')} ({x.get('link')})" for x in results
    )


if __name__ == "__main__":
    load_products()  # fail early if the catalogue is broken
    try:
        from embedder import embed_texts

        embed_texts(["warm up"])  # load the model now, so the first customer question is fast
    except Exception as e:
        print(f"(model warm-up skipped: {type(e).__name__})")
    mcp.run(transport="streamable-http")  # http://127.0.0.1:8001/mcp
