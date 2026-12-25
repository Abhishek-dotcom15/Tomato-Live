"""Private, push-based worker. Only queue infrastructure invokes this function."""
from typing import Any

from vercel.queue import subscribe

from tomato.cloud import TOPIC, consume


@subscribe(topic=TOPIC, retry_after=2)
async def dispatch_order(message: dict[str, Any]) -> None:
    await consume(message["order_id"])
