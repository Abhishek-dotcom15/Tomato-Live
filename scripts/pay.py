"""Sign and submit one synthetic payment using exactly the bytes sent."""
import argparse
import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
import httpx

from simulate import signed_payment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("order_id")
    parser.add_argument("total", type=int, help="Total from the order JSON, in paise")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    if urlsplit(args.base_url).hostname in ("localhost", "127.0.0.1", "::1"):
        load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    secret = os.getenv("PAYMENT_WEBHOOK_SECRET")
    if not secret:
        parser.error("Set PAYMENT_WEBHOOK_SECRET for the target")
    event = signed_payment({"id": args.order_id, "total": args.total}, secret.encode())
    response = httpx.post(args.base_url.rstrip("/") + "/api/payments/webhook", **event, timeout=10)
    print(response.status_code, response.text)
    response.raise_for_status()


if __name__ == "__main__":
    main()
