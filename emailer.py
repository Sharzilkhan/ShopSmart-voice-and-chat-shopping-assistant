"""Sends the order confirmation email (with the slip) over SMTP.

Set these in .env (see .env.example). Gmail needs an App Password (Google Account -> Security -> App passwords).
Failure to send never cancels the order: the result is stored on the order and shown to the customer.
"""
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr

import slip
from config import (
    ORDER_NOTIFY_EMAIL, SMTP_FROM, SMTP_HOST, SMTP_PASSWORD, SMTP_PORT, SMTP_USER, STORE_NAME,
)
from logger_setup import get_logger, log_event

logger = get_logger()


def configured() -> bool:
    return bool(SMTP_HOST and SMTP_USER and SMTP_PASSWORD)


def build_message(o: dict) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = f"Order {o['id']} confirmed - {STORE_NAME}"   # only our own values in headers
    msg["From"] = formataddr((STORE_NAME, SMTP_FROM))
    msg["To"] = o["customer"]["email"]
    msg.set_content(slip.slip_text(o))
    msg.add_alternative(slip.slip_html(o), subtype="html")
    return msg


def send_order_email(o: dict) -> tuple[str, str]:
    """Returns (status, detail): status is 'sent', 'failed' or 'not_configured'. Never raises."""
    if not configured():
        return "not_configured", "Email is not set up on this store."
    try:
        msg = build_message(o)
        recipients = [o["customer"]["email"]] + ([ORDER_NOTIFY_EMAIL] if ORDER_NOTIFY_EMAIL else [])
        if SMTP_PORT == 465:
            server = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=20, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20)
        with server:
            if SMTP_PORT != 465:
                server.starttls(context=ssl.create_default_context())
            server.login(SMTP_USER, SMTP_PASSWORD)
            server.send_message(msg, from_addr=SMTP_FROM, to_addrs=recipients)
        log_event(logger, "Order email sent", order_id=o["id"], to=o["customer"]["email"])
        return "sent", ""
    except Exception as ex:
        # the message can contain server details; keep only the type + short text, never the password
        logger.exception("Order email failed")
        return "failed", f"{type(ex).__name__}"
