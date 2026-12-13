"""Checkout tests: address validation, server-side totals, COD + UPI, email slip, safety checks.
No network, no API keys, no models needed.   Run: python test_checkout.py"""
import email
import json
import re
import sys
import tempfile
from email import policy
from pathlib import Path

import config

tmp = Path(tempfile.mkdtemp())
config.CART_FILE, config.ORDERS_FILE, config.LOG_DIR = tmp / "cart.json", tmp / "orders.json", tmp / "logs"
config.UPI_ID = "shop@upi"

import cart, emailer, orders, slip  # noqa: E402
cart.CART_FILE, orders.ORDERS_FILE, orders.UPI_ID = config.CART_FILE, config.ORDERS_FILE, "shop@upi"
import main  # noqa: E402
main.UPI_ID = "shop@upi"
from fastapi.testclient import TestClient  # noqa: E402

c = TestClient(main.app)
def ok(msg): print("PASS", msg)

# ---- fake SMTP server (captures what would be sent) ----
sent, smtp_mode = [], {"fail": False}
class FakeSMTP:
    def __init__(self, host, port, timeout=0, context=None): self.host, self.port = host, port
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def starttls(self, context=None): pass
    def login(self, user, pw):
        if smtp_mode["fail"]: raise OSError("boom")
    def send_message(self, msg, from_addr=None, to_addrs=None): sent.append((msg, from_addr, to_addrs))
emailer.smtplib.SMTP = FakeSMTP
emailer.SMTP_HOST, emailer.SMTP_USER, emailer.SMTP_PASSWORD = "smtp.test", "shop@test.com", "app-password"
emailer.SMTP_FROM, emailer.ORDER_NOTIFY_EMAIL, emailer.SMTP_PORT = "shop@test.com", "owner@test.com", 587

GOOD = {"name": "Asha Verma", "email": "Asha@Example.com", "mobile": "+91 98765 43210",
        "address": "12 MI Road, Near Statue Circle", "city": "Jaipur", "state": "Rajasthan", "pincode": "302001"}

# 1. pages + config
assert "Delivery details" in c.get("/checkout").text
cfg = c.get("/checkout/config").json()
assert cfg["upi_enabled"] and cfg["email_enabled"] and cfg["upi_id"] == "shop@upi", cfg
ok("checkout page + config")

# 2. empty cart is refused
r = c.post("/checkout/address", json=GOOD)
assert r.status_code == 400 and "cart is empty" in r.json()["detail"]["message"], r.text
ok("empty cart refused")

cart.add("P011", 2); cart.add("P021", 1)          # 2 x 2999 + 2799 = 8797

# 3. validation: each bad field reported
bad = {"name": "A", "email": "nope", "mobile": "12345", "address": "x", "city": "", "state": "", "pincode": "0123"}
r = c.post("/checkout/address", json=bad)
assert r.status_code == 400 and set(r.json()["detail"]["fields"]) == set(bad), r.json()
inj = c.post("/checkout/address", json={**GOOD, "email": "a@b.com\nBcc: evil@x.com"})
assert inj.status_code == 400 and "email" in inj.json()["detail"]["fields"], inj.text
ok("validation: all bad fields reported, email header injection rejected")

# 4. draft: server-side totals, normalised data, same draft updated
d = c.post("/checkout/address", json=GOOD).json()
o = d["order"]
assert o["total"] == 8797 and o["total_text"] == "Rs 8,797" and o["status"] == "DRAFT", o
assert o["customer"]["mobile"] == "+91 9876543210" and o["customer"]["email"] == "asha@example.com"
assert "token" not in o and d["token"] and o["upi_link"].startswith("upi://pay?pa=shop%40upi") and "am=8797.00" in o["upi_link"]
oid, tok = d["order_id"], d["token"]
d2 = c.post("/checkout/address", json={**GOOD, "city": "Jodhpur", "order_id": oid, "token": tok}).json()
assert d2["order_id"] == oid and d2["order"]["customer"]["city"] == "Jodhpur"
for mobile in ["09876543210", "919876543210", "9876543210"]:
    assert orders.validate_customer({**GOOD, "mobile": mobile})["mobile"] == "+91 9876543210", mobile
ok("draft: totals computed on server, data normalised, edit keeps the same order id")

# 5. access control + QR + slip before confirmation
assert c.get(f"/orders/{oid}", params={"token": "wrong"}).status_code == 404
assert c.get(f"/orders/{oid}", params={"token": tok}).json()["order"]["id"] == oid
assert c.get(f"/orders/{oid}/qr.svg", params={"token": "wrong"}).status_code == 404
qr = c.get(f"/orders/{oid}/qr.svg", params={"token": tok})
assert qr.status_code == 200 and "svg" in qr.headers["content-type"] and b"<svg" in qr.content
assert c.get(f"/orders/{oid}/slip", params={"token": tok}).status_code == 409   # not confirmed yet
ok("wrong token -> 404, QR is an SVG, slip refused before confirmation")

# 6. UPI: needs a 12-digit reference
r = c.post(f"/orders/{oid}/confirm", json={"token": tok, "method": "UPI", "utr": "123"})
assert r.status_code == 400 and "utr" in r.json()["detail"]["fields"], r.text
assert c.post(f"/orders/{oid}/confirm", json={"token": tok, "method": "BITCOIN"}).status_code == 400
assert c.post(f"/orders/{oid}/confirm", json={"token": "wrong", "method": "COD"}).status_code == 404
assert cart.items()["count"] == 3, "cart must be untouched after failed confirms"

# 7. UPI confirm -> paid, cart cleared, email with slip
r = c.post(f"/orders/{oid}/confirm", json={"token": tok, "method": "UPI", "utr": "412345678901"}).json()
o = r["order"]
assert o["status"] == "CONFIRMED" and o["paid"] is True and not r["already_confirmed"], o
assert "verifying" in o["payment_label"] and "412345678901" in o["payment_label"], o["payment_label"]
assert o["email"]["status"] == "sent", o["email"]
assert cart.items()["count"] == 0
assert len(sent) == 1
msg, frm, to = sent[0]
assert to == ["asha@example.com", "owner@test.com"] and msg["To"] == "asha@example.com", to
parsed = email.message_from_bytes(msg.as_bytes(), policy=policy.default)
text = parsed.get_body(("plain",)).get_content(); html = parsed.get_body(("html",)).get_content()
for must in [oid, "BassBuds Neo", "AeroRun Pro", "Rs 5,998", "Rs 8,797", "Jodhpur", "PAYMENT DONE"]:
    assert must in html or must in text, must
assert "Rs 8,797" in text and "DONE" in text and oid in msg["Subject"]
ok("UPI confirm: paid, cart cleared, one email to customer (+ owner copy) with items, total, payment status")

# 8. idempotent: pressing confirm twice never makes a second order or email
again = c.post(f"/orders/{oid}/confirm", json={"token": tok, "method": "COD"}).json()
assert again["already_confirmed"] and again["order"]["payment"]["method"] == "UPI" and len(sent) == 1
ok("confirm twice: same order, no second email, payment method not overwritten")

# 9. slip page
page = c.get(f"/orders/{oid}/slip", params={"token": tok}).text
assert "PAYMENT DONE" in page and "Rs 8,797" in page and "window.print" in page
ok("printable slip page")

# 10. COD order with hostile input -> pending, escaped everywhere
cart.add("P031", 1)
evil = {**GOOD, "name": "<script>alert(1)</script>", "address": "<img src=x onerror=alert(2)> Street 5"}
d = c.post("/checkout/address", json=evil).json(); oid2, tok2 = d["order_id"], d["token"]
r = c.post(f"/orders/{oid2}/confirm", json={"token": tok2, "method": "COD"}).json()["order"]
assert r["paid"] is False and "NOT PAID YET" in r["payment_label"] and r["payment"]["status"] == "PENDING"
page = c.get(f"/orders/{oid2}/slip", params={"token": tok2}).text
html2 = email.message_from_bytes(sent[1][0].as_bytes(), policy=policy.default).get_body(("html",)).get_content()
for h in (page, html2):
    assert "<script>alert(1)" not in h and "<img src=x" not in h and "&lt;script&gt;" in h
assert "PAYMENT PENDING" in page and "PAYMENT PENDING" in html2
ok("COD: payment pending shown; names/addresses are HTML-escaped in slip and email")

# 11. duplicate UPI reference refused
cart.add("P034", 1)
d = c.post("/checkout/address", json=GOOD).json()
r = c.post(f"/orders/{d['order_id']}/confirm", json={"token": d["token"], "method": "UPI", "utr": "412345678901"})
assert r.status_code == 409, r.text
ok("same UPI reference cannot be reused")

# 12. admin: mark paid
before = orders.mark_paid(oid2, "")
assert orders.is_paid(before) and "COD" in orders.METHODS and "PAID" in orders.payment_label(before)
assert orders.mark_paid(oid)["payment"]["verified"] is True and "verifying" not in orders.payment_label(orders.get_order(oid, tok))
ok("python orders.py paid: COD cash collected / UPI verified")

# 13. stock / price changed between address and payment -> refused, nothing sent
n_mail = len(sent)
real_get = orders.get_product
orders.get_product = lambda pid: {**real_get(pid), "price": real_get(pid)["price"] + 100}
r = c.post(f"/orders/{d['order_id']}/confirm", json={"token": d["token"], "method": "COD"})
assert r.status_code == 409 and "price" in r.json()["detail"]["message"].lower()
orders.get_product = lambda pid: {**real_get(pid), "stock": 0}
r = c.post(f"/orders/{d['order_id']}/confirm", json={"token": d["token"], "method": "COD"})
assert r.status_code == 409 and "no longer available" in r.json()["detail"]["message"]
orders.get_product = real_get
assert len(sent) == n_mail and cart.items()["count"] == 1
ok("price or stock changed after address step -> 409, cart kept, no email")

# 14. email failure / not configured never break the order
smtp_mode["fail"] = True
r = c.post(f"/orders/{d['order_id']}/confirm", json={"token": d["token"], "method": "COD"}).json()["order"]
assert r["status"] == "CONFIRMED" and r["email"]["status"] == "failed" and "app-password" not in json.dumps(r)
smtp_mode["fail"] = False
cart.add("P035", 1); d3 = c.post("/checkout/address", json=GOOD).json()
emailer.SMTP_HOST = ""
r = c.post(f"/orders/{d3['order_id']}/confirm", json={"token": d3["token"], "method": "COD"}).json()["order"]
assert r["status"] == "CONFIRMED" and r["email"]["status"] == "not_configured"
ok("SMTP failure / missing SMTP: order still confirmed, status recorded, no secrets leaked")

# 15. UPI disabled
orders.UPI_ID = main.UPI_ID = ""
cart.add("P035", 1); d4 = c.post("/checkout/address", json=GOOD).json()
r = c.post(f"/orders/{d4['order_id']}/confirm", json={"token": d4["token"], "method": "UPI", "utr": "999999999999"})
assert r.status_code == 400 and "not set up" in r.json()["detail"]["message"]
assert c.get(f"/orders/{d4['order_id']}/qr.svg", params={"token": d4["token"]}).status_code == 404
ok("UPI disabled when UPI_ID is empty")

saved = json.loads(config.ORDERS_FILE.read_text(encoding="utf-8"))
assert saved[oid]["status"] == "CONFIRMED" and len([o for o in saved.values() if o["status"] == "CONFIRMED"]) == 4
print("\nALL CHECKOUT TESTS PASSED")
