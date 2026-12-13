"""Orders: checkout draft -> confirmed order, totals, payment status. Stored in data/orders.json.

Flow:  create_draft()  (address page)  ->  confirm()  (payment page)  ->  slip + email
Prices always come from the catalogue on the server, never from the browser.

Admin commands (local, no login needed because you run them on the server):
    python orders.py list
    python orders.py show ORD-20261028-ABC123
    python orders.py paid ORD-20261028-ABC123     # cash collected / UPI payment seen in your bank app
"""
import json
import os
import re
import secrets
import sys
import threading
from datetime import datetime
from urllib.parse import quote

import cart
from catalog import format_price, get_product
from config import DELIVERY_FEE, ORDERS_FILE, STORE_NAME, UPI_ID, UPI_PAYEE_NAME
from logger_setup import get_logger, log_event

logger = get_logger()
_lock = threading.Lock()

METHODS = {"COD": "Cash on delivery", "UPI": "UPI (QR code)"}
_ID_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O/1/I, easier to read out loud


class OrderError(Exception):
    def __init__(self, message: str, status: int = 400, fields: dict | None = None):
        super().__init__(message)
        self.message, self.status, self.fields = message, status, fields or {}


# ---------------------------------------------------------------- validation
def _clean(text, limit: int) -> str:
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", str(text or ""))   # control characters (keeps \n and \t)
    return re.sub(r"[ \t]+", " ", text).strip()[:limit]


def validate_customer(data: dict) -> dict:
    """Returns the cleaned customer dict, or raises OrderError with a message per bad field."""
    errors: dict[str, str] = {}
    name = _clean(data.get("name"), 80)
    email = _clean(data.get("email"), 254).lower()
    mobile_raw = re.sub(r"[\s\-()]", "", _clean(data.get("mobile"), 20))
    address = _clean(data.get("address"), 250)
    city = _clean(data.get("city"), 60)
    state = _clean(data.get("state"), 60)
    pincode = re.sub(r"\s", "", _clean(data.get("pincode"), 10))

    if len(name) < 2:
        errors["name"] = "Please enter your full name."
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]{2,}", email):
        errors["email"] = "Please enter a valid email address."
    digits = re.sub(r"^(\+?91|0)", "", mobile_raw) if len(re.sub(r"\D", "", mobile_raw)) > 10 else mobile_raw
    if not re.fullmatch(r"[6-9]\d{9}", digits):
        errors["mobile"] = "Enter a 10-digit Indian mobile number."
    if len(address) < 5:
        errors["address"] = "Please enter your full address (house, street, area)."
    if len(city) < 2:
        errors["city"] = "Please enter your city."
    if len(state) < 2:
        errors["state"] = "Please enter your state."
    if not re.fullmatch(r"[1-9]\d{5}", pincode):
        errors["pincode"] = "Enter a 6-digit PIN code."
    if errors:
        raise OrderError("Please fix the highlighted fields.", 400, errors)
    return {"name": name, "email": email, "mobile": f"+91 {digits}", "address": address,
            "city": city, "state": state, "pincode": pincode}


# ---------------------------------------------------------------- storage
def _load() -> dict:
    try:
        return json.loads(ORDERS_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def _save(orders: dict):
    ORDERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = ORDERS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(orders, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, ORDERS_FILE)  # atomic: a crash can't leave a half-written file


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _new_id(existing: dict) -> str:
    while True:
        oid = f"ORD-{datetime.now():%Y%m%d}-" + "".join(secrets.choice(_ID_CHARS) for _ in range(6))
        if oid not in existing:
            return oid


def _items_from_cart() -> tuple[list[dict], float]:
    data = cart.items()
    if not data["items"]:
        raise OrderError("Your cart is empty.", 400)
    items = [
        {"id": i["id"], "name": i["name"], "brand": i["brand"], "unit_price": i["price"],
         "quantity": i["quantity"], "subtotal": i["subtotal"]}
        for i in data["items"]
    ]
    return items, sum(i["subtotal"] for i in items)


def get_order(order_id: str, token: str) -> dict:
    o = _load().get(order_id)
    # same message for "missing" and "wrong token", so ids can't be probed
    if not o or not secrets.compare_digest(str(o.get("token", "")), str(token or "")):
        raise OrderError("Order not found.", 404)
    return o


# ---------------------------------------------------------------- draft + confirm
def create_draft(customer_data: dict, order_id: str = "", token: str = "") -> dict:
    """Address page. Snapshots the cart and totals. Passing the id+token of an existing draft updates it."""
    customer = validate_customer(customer_data)
    items, subtotal = _items_from_cart()
    fee = float(DELIVERY_FEE or 0)
    with _lock:
        orders = _load()
        existing = orders.get(order_id) if order_id else None
        if existing and secrets.compare_digest(str(existing.get("token", "")), str(token or "")) \
                and existing["status"] == "DRAFT":
            o = existing
        else:
            o = {"id": _new_id(orders), "token": secrets.token_urlsafe(12), "status": "DRAFT",
                 "created_at": _now(), "payment": {"method": "", "status": "", "reference": "", "verified": False},
                 "email": {"status": "", "detail": ""}}
        o.update(customer=customer, items=items, subtotal=subtotal, delivery_fee=fee, total=subtotal + fee)
        orders[o["id"]] = o
        _save(orders)
    log_event(logger, "Checkout draft saved", order_id=o["id"], total=o["total"])
    return o


def confirm(order_id: str, token: str, method: str, utr: str = "") -> tuple[dict, bool]:
    """Payment page. Returns (order, already_confirmed). Safe to call twice (no double order, no double email)."""
    method = (method or "").upper()
    if method not in METHODS:
        raise OrderError("Choose a payment method.", 400)
    utr = re.sub(r"\s", "", utr or "")
    with _lock:
        orders = _load()
        o = orders.get(order_id)
        if not o or not secrets.compare_digest(str(o.get("token", "")), str(token or "")):
            raise OrderError("Order not found.", 404)
        if o["status"] == "CONFIRMED":
            return o, True

        if method == "UPI":
            if not UPI_ID:
                raise OrderError("UPI payment is not set up for this store. Please choose cash on delivery.", 400)
            if not re.fullmatch(r"\d{12}", utr):
                raise OrderError("Enter the 12-digit UPI reference number (UTR) from your payment.", 400, {"utr": "12 digits, from your UPI app."})
            if any(x["payment"].get("reference") == utr for x in orders.values() if x["id"] != o["id"]):
                raise OrderError("That UPI reference was already used for another order.", 409, {"utr": "Already used."})

        # last check: stock and prices may have changed since the customer filled in the address
        for i in o["items"]:
            p = get_product(i["id"])
            if not p or p["stock"] < i["quantity"]:
                raise OrderError(f"Sorry, {i['name']} is no longer available in that quantity. Please review your cart.", 409)
            if abs(p["price"] - i["unit_price"]) > 0.001:
                raise OrderError(f"The price of {i['name']} changed. Please go back to your cart and check out again.", 409)

        if method == "UPI":
            o["payment"] = {"method": "UPI", "status": "PAID", "reference": utr, "verified": False, "paid_at": _now()}
        else:
            o["payment"] = {"method": "COD", "status": "PENDING", "reference": "", "verified": False}
        o["status"] = "CONFIRMED"
        o["confirmed_at"] = _now()
        orders[o["id"]] = o
        _save(orders)

    cart.clear()
    log_event(logger, "Order confirmed", order_id=o["id"], method=method, total=o["total"])
    return o, False


def set_email_result(order_id: str, status: str, detail: str = ""):
    with _lock:
        orders = _load()
        if order_id in orders:
            orders[order_id]["email"] = {"status": status, "detail": detail[:200]}
            _save(orders)


def mark_paid(order_id: str, reference: str = "") -> dict:
    with _lock:
        orders = _load()
        o = orders.get(order_id)
        if not o or o["status"] != "CONFIRMED":
            raise OrderError("No confirmed order with that id.", 404)
        pay = o["payment"]
        pay.update(status="PAID", verified=True, paid_at=pay.get("paid_at") or _now())
        if reference:
            pay["reference"] = reference
        _save(orders)
    return o


# ---------------------------------------------------------------- presentation
def payment_label(o: dict) -> str:
    p, total = o["payment"], format_price(o["total"])
    if p["method"] == "COD":
        return (f"Cash on delivery - PAID ({total} collected)" if p["status"] == "PAID"
                else f"Cash on delivery - NOT PAID YET. Please pay {total} in cash when the order arrives.")
    if p["method"] == "UPI":
        ref = f" (UPI ref {p['reference']})" if p.get("reference") else ""
        return (f"UPI - PAID{ref}" if p.get("verified")
                else f"UPI - PAID{ref}. The store is verifying the payment.")
    return "Payment not selected yet"


def is_paid(o: dict) -> bool:
    return o["payment"].get("status") == "PAID"


def upi_link(o: dict) -> str:
    """The payment link that UPI apps open when the QR code is scanned."""
    q = lambda s: quote(str(s), safe="")
    return (f"upi://pay?pa={q(UPI_ID)}&pn={q(UPI_PAYEE_NAME)}&am={o['total']:.2f}"
            f"&cu=INR&tr={q(o['id'])}&tn={q('Order ' + o['id'])}")


def qr_svg(data: str) -> bytes:
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        raise OrderError("QR codes need the 'qrcode' package: pip install qrcode", 500)
    import io

    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue()


def view(o: dict) -> dict:
    """The order as the browser needs it (no token, with display text for money)."""
    items = [{**i, "unit_price_text": format_price(i["unit_price"]), "subtotal_text": format_price(i["subtotal"])}
             for i in o["items"]]
    return {
        **{k: v for k, v in o.items() if k != "token"},
        "items": items, "subtotal_text": format_price(o["subtotal"]),
        "delivery_fee_text": format_price(o["delivery_fee"]), "total_text": format_price(o["total"]),
        "payment_label": payment_label(o), "paid": is_paid(o), "store": STORE_NAME,
        "method_name": METHODS.get(o["payment"].get("method", ""), ""),
        "upi_link": upi_link(o) if UPI_ID else "",
    }


# ---------------------------------------------------------------- admin CLI
if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["list"]:
        for o in _load().values():
            if o["status"] == "CONFIRMED":
                print(f"{o['id']}  {o['confirmed_at']}  {format_price(o['total']):>12}  "
                      f"{o['customer']['name']:<20}  {payment_label(o)}")
    elif args[:1] == ["show"] and len(args) == 2:
        o = _load().get(args[1])
        print(json.dumps({**o, "token": "***"}, indent=2, ensure_ascii=False) if o else "No such order.")
    elif args[:1] == ["paid"] and len(args) >= 2:
        try:
            o = mark_paid(args[1], args[2] if len(args) > 2 else "")
            print(f"{o['id']}: {payment_label(o)}")
        except OrderError as e:
            print(e.message)
    else:
        print(__doc__)
