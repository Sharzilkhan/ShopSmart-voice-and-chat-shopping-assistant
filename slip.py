"""Order slip: one renderer used for the confirmation email AND the printable slip page.
Everything a customer typed is HTML-escaped (names and addresses are untrusted input)."""
from html import escape as e

import orders
from catalog import format_price
from config import STORE_NAME


def _when(o: dict) -> str:
    return (o.get("confirmed_at") or o.get("created_at") or "").replace("T", " ")


def slip_html(o: dict) -> str:
    """Inline-styled fragment (email clients ignore <style> blocks, so everything is inline)."""
    paid = orders.is_paid(o)
    c, p = o["customer"], o["payment"]
    badge_bg, badge_fg = ("#e1f5ee", "#0b7d5f") if paid else ("#fff3d6", "#7a5400")
    badge = "PAYMENT DONE" if paid else "PAYMENT PENDING"
    cell = "padding:9px 8px;border-bottom:1px solid #e3e9e7;"
    rows = "".join(
        f'<tr><td style="{cell}">{e(i["name"])}<br><span style="color:#6c7d79;font-size:12px">{e(i["brand"])}</span></td>'
        f'<td style="{cell}text-align:center">{i["quantity"]}</td>'
        f'<td style="{cell}text-align:right">{e(format_price(i["unit_price"]))}</td>'
        f'<td style="{cell}text-align:right"><b>{e(format_price(i["subtotal"]))}</b></td></tr>'
        for i in o["items"]
    )
    fee_row = (f'<tr><td colspan="3" style="padding:6px 8px;text-align:right;color:#455653">Delivery</td>'
               f'<td style="padding:6px 8px;text-align:right">{e(format_price(o["delivery_fee"]))}</td></tr>'
               if o["delivery_fee"] else
               '<tr><td colspan="3" style="padding:6px 8px;text-align:right;color:#455653">Delivery</td>'
               '<td style="padding:6px 8px;text-align:right">Free</td></tr>')
    method = orders.METHODS.get(p["method"], "")
    return f"""<div style="font-family:Segoe UI,Arial,sans-serif;max-width:640px;margin:0 auto;color:#11201e;background:#ffffff;border:1px solid #dce5e2;border-radius:12px;overflow:hidden">
<div style="background:#0e3b36;color:#ffffff;padding:18px 22px"><div style="font-size:22px;font-weight:700">{e(STORE_NAME)}</div>
<div style="color:#c9f0e3;font-size:14px">Order confirmation and payment slip</div></div>
<div style="padding:20px 22px">
<table role="presentation" width="100%" style="border-collapse:collapse"><tr>
<td style="vertical-align:top"><div style="color:#6c7d79;font-size:12px">ORDER NUMBER</div><div style="font-size:18px;font-weight:700">{e(o["id"])}</div>
<div style="color:#6c7d79;font-size:13px;margin-top:2px">{e(_when(o))}</div></td>
<td style="vertical-align:top;text-align:right"><span style="display:inline-block;background:{badge_bg};color:{badge_fg};font-weight:700;font-size:13px;padding:6px 12px;border-radius:999px">{badge}</span></td></tr></table>
<table role="presentation" width="100%" style="border-collapse:collapse;margin-top:18px;font-size:14px">
<tr style="background:#f5f8f7;color:#455653;font-size:12px"><th style="padding:8px;text-align:left">Item</th><th style="padding:8px">Qty</th><th style="padding:8px;text-align:right">Price</th><th style="padding:8px;text-align:right">Amount</th></tr>
{rows}
<tr><td colspan="3" style="padding:10px 8px 6px;text-align:right;color:#455653">Subtotal</td><td style="padding:10px 8px 6px;text-align:right">{e(format_price(o["subtotal"]))}</td></tr>
{fee_row}
<tr><td colspan="3" style="padding:8px;text-align:right;font-size:16px"><b>Total</b></td><td style="padding:8px;text-align:right;font-size:18px"><b>{e(format_price(o["total"]))}</b></td></tr>
</table>
<div style="margin-top:16px;padding:12px 14px;border-radius:10px;background:{badge_bg};color:{badge_fg};font-size:14px"><b>Payment:</b> {e(method)}<br>{e(orders.payment_label(o))}</div>
<table role="presentation" width="100%" style="border-collapse:collapse;margin-top:18px;font-size:14px"><tr>
<td style="vertical-align:top;width:50%"><div style="color:#6c7d79;font-size:12px">DELIVER TO</div><div style="white-space:pre-line"><b>{e(c["name"])}</b><br>{e(c["address"])}<br>{e(c["city"])}, {e(c["state"])} - {e(c["pincode"])}</div></td>
<td style="vertical-align:top"><div style="color:#6c7d79;font-size:12px">CONTACT</div><div>{e(c["mobile"])}<br>{e(c["email"])}</div></td></tr></table>
<p style="color:#6c7d79;font-size:12px;margin:20px 0 0">Thank you for shopping with {e(STORE_NAME)}. Keep this slip for your records.</p>
</div></div>"""


def slip_text(o: dict) -> str:
    c = o["customer"]
    lines = [f"{STORE_NAME} - Order confirmation", f"Order {o['id']}  ({_when(o)})", "", "ITEMS"]
    for i in o["items"]:
        lines.append(f"  {i['quantity']} x {i['name']}  @ {format_price(i['unit_price'])} = {format_price(i['subtotal'])}")
    lines += ["", f"Subtotal: {format_price(o['subtotal'])}",
              f"Delivery: {format_price(o['delivery_fee']) if o['delivery_fee'] else 'Free'}",
              f"TOTAL:    {format_price(o['total'])}", "",
              f"PAYMENT ({orders.METHODS.get(o['payment']['method'], '')}): "
              f"{'DONE' if orders.is_paid(o) else 'PENDING'}", f"  {orders.payment_label(o)}", "",
              "DELIVER TO", f"  {c['name']}", f"  {c['address']}", f"  {c['city']}, {c['state']} - {c['pincode']}",
              f"  {c['mobile']}  {c['email']}", "", f"Thank you for shopping with {STORE_NAME}."]
    return "\n".join(lines)


def slip_page(o: dict) -> str:
    """Printable full page for browsers (Print -> Save as PDF)."""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Order {e(o["id"])} - {e(STORE_NAME)}</title>
<style>body{{margin:0;background:#f5f8f7;padding:20px 12px}}.bar{{max-width:640px;margin:0 auto 14px;display:flex;gap:10px;justify-content:flex-end;font-family:Segoe UI,Arial,sans-serif}}
.bar button,.bar a{{border:1.5px solid #0e3b36;background:#0e3b36;color:#fff;border-radius:10px;padding:8px 16px;font:600 14px Segoe UI,Arial,sans-serif;cursor:pointer;text-decoration:none}}
.bar a{{background:transparent;color:#0e3b36}}@media print{{body{{background:#fff;padding:0}}.bar{{display:none}}}}</style></head><body>
<div class="bar"><a href="/">Back to shop</a><button type="button" onclick="window.print()">Print / Save as PDF</button></div>
{slip_html(o)}
<script>if (location.search.includes("print=1")) window.addEventListener("load", () => setTimeout(() => window.print(), 300));</script>
</body></html>"""
