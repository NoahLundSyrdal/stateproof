"""Offline example for Watch. Never run against live services."""

import argparse
import os

import resend
import stripe

parser = argparse.ArgumentParser()
parser.add_argument("--stable-keys", action="store_true")
args = parser.parse_args()

# Keep this demonstration local even if a user accidentally runs it directly.
if not (
    stripe.api_base.startswith("http://127.0.0.1:")
    and resend.api_url.startswith("http://127.0.0.1:")
):
    raise SystemExit("Run with stateproof watch --stripe --resend")

client = stripe.StripeClient(os.environ["STRIPE_SECRET_KEY"])
payment = client.v1.charges.create(
    {"amount": 3500, "currency": "usd", "source": "tok_visa"},
    options={"idempotency_key": "order-42-payment"} if args.stable_keys else {},
)
if not payment.paid:
    raise SystemExit("Charge failed")
resend.Emails.send(
    {
        "from": "shop@example.invalid",
        "to": ["buyer@example.invalid"],
        "subject": "Order 42",
        "text": "Payment received.",
    },
    options={"idempotency_key": "order-42-receipt"} if args.stable_keys else {},
)
