"""Order support. A local intent model chooses reads. Only their results supply facts."""

import math
import re
from collections import Counter
from collections.abc import Callable


PREP_BUDGET_SECONDS = 15 * 60
TERMINAL = {"CANCELLED", "DELIVERED"}
STAGES = {
    "PLACED": "Your order has been placed.",
    "ACCEPTED": "The restaurant has accepted your order.",
    "READY": "Your order is ready for pickup.",
    "PICKED_UP": "The rider has picked up your order.",
    "DELIVERED": "Your order has been delivered.",
    "CANCELLED": "Your order has been cancelled.",
}

# Small supervised training set for a two-intent multinomial naive Bayes model.
# Neither order records nor user questions become training data.
EXAMPLES = {
    "status": (
        "where is my order", "when will my delivery arrive", "track the rider",
        "where is the driver now", "what is the current order status",
        "has it been picked up", "show my order progress", "is the food ready",
        "what is the ETA", "can I get a delivery update", "how far away is it",
        "where is my food", "locate my rider", "when can I expect my order",
        "has my order been delivered", "how much time is left",
        "is it out for delivery", "show the last rider location",
        "what stage is it at", "is the restaurant preparing my meal",
    ),
    "delay": (
        "why is my order late", "what caused the delay", "why is it taking so long",
        "why is the delivery delayed", "why is the rider late", "is it overdue",
        "my order is taking forever", "what is holding up delivery",
        "my food has not arrived yet", "is my order running behind schedule",
        "what is the reason for this delay", "what is taking so long",
        "still waiting for my order", "has the rider been delayed",
        "why is it late", "my order is stuck",
        "what is the holdup", "what is delaying delivery",
        "an hour has passed and I am still waiting", "explain the lateness",
    ),
}


def _words(text: str) -> list[str]:
    # Topic and function words occur in both intents. With a small training set
    # they can overwhelm the actual question.
    ignore = {
        "the", "a", "is", "it", "my", "order", "rider", "food", "delivery", "for",
        "what", "i", "am", "has", "can", "been", "this", "and", "an", "will",
    }
    return [token for token in re.findall(r"[a-z]+", text.lower()) if token not in ignore]


def _train() -> dict[str, float]:
    """Equal priors and add-one smoothing. Keep the log odds for each word."""
    counts = {
        intent: Counter(_words(" ".join(samples)))
        for intent, samples in EXAMPLES.items()
    }
    vocabulary = counts["delay"].keys() | counts["status"].keys()

    def probability(intent, word):
        counts_for_intent = counts[intent]
        return (counts_for_intent[word] + 1) / (counts_for_intent.total() + len(vocabulary))

    return {
        word: math.log(probability("delay", word) / probability("status", word))
        for word in vocabulary
    }


LOG_ODDS = _train()


def _intent(question: str) -> str:
    score = sum(LOG_ODDS.get(word, 0) for word in _words(question))
    # For unfamiliar questions, use the smaller read scope.
    return "delay" if score > 0 else "status"


def _number(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def classify(snapshot: dict, evidence: dict) -> str:
    """Ops classification from the same read snapshot as the customer answer."""
    state = snapshot.get("status")
    if not isinstance(state, str) or state in TERMINAL or state not in STAGES:
        return "UNKNOWN"
    assigned = bool(snapshot.get("rider_id"))
    if state == "PICKED_UP" and not assigned:
        return "UNKNOWN"
    if assigned and snapshot.get("stale") and state in {"READY", "PICKED_UP"}:
        return "LOCATION_STALE"

    now = evidence.get("now")
    due = evidence.get("promised_at")
    since = evidence.get("stage_since")
    if not all(map(_number, (now, due, since))) or since > now:
        return "UNKNOWN"
    if state == "ACCEPTED" and snapshot.get("paid") and now - since > PREP_BUDGET_SECONDS:
        return "PREPARATION_DELAY"
    if now <= due:
        return "NOT_LATE"
    if state == "PICKED_UP" and assigned:
        return "IN_TRANSIT_DELAY"
    if state == "READY" and not assigned:
        if evidence.get("no_rider"):
            return "UNKNOWN" if evidence.get("pending_offer") else "NO_ELIGIBLE_RIDER"
        expired = evidence.get("expired_offers")
        if type(expired) is int and expired > 0:
            return "OFFER_TIMEOUT"
    return "UNKNOWN"


def _explanation(reason: str, evidence: dict) -> str:
    if reason == "NOT_LATE":
        return "The promised delivery time has not passed."
    if reason == "LOCATION_STALE":
        return "The missing location signal does not establish a cause for delay."
    if reason == "NO_ELIGIBLE_RIDER":
        return "The last dispatch search found no eligible rider."
    if reason == "OFFER_TIMEOUT":
        count = evidence["expired_offers"]
        text = f"{count} rider offer{'s' if count != 1 else ''} expired without acceptance."
        if evidence.get("pending_offer"):
            text += " Another offer is awaiting a response."
        return text
    if reason in {"PREPARATION_DELAY", "IN_TRANSIT_DELAY"}:
        minutes = int((evidence["now"] - evidence["stage_since"]) // 60)
        elapsed = f"{minutes} minute{'s' if minutes != 1 else ''}"
        if reason == "PREPARATION_DELAY":
            return f"Preparation has exceeded its target. The restaurant accepted {elapsed} ago."
        return f"The promised delivery time has passed. Pickup was {elapsed} ago."
    return "I cannot verify a reason for a delay from the available records."


def _summary(snapshot: dict) -> list[str]:
    state = snapshot["status"]
    parts = [STAGES[state]]
    if state == "PLACED":
        if snapshot.get("paid") is True:
            parts.append("Payment has been confirmed.")
        elif snapshot.get("paid") is False:
            parts.append("Payment has not been confirmed yet.")
    if state == "READY":
        parts.append("A rider is assigned." if snapshot.get("rider_id") else "No rider is assigned yet.")
    if state in {"READY", "PICKED_UP"} and snapshot.get("rider_id"):
        point = snapshot.get("rider")
        if snapshot.get("stale"):
            parts.append("The rider's location is out of date.")
        elif isinstance(point, dict) and _number(point.get("lat")) and _number(point.get("lng")):
            parts.append(f"Last reported rider position: {point['lat']:.5f}, {point['lng']:.5f}.")
    return parts


def ask(
    question: str,
    get_order_snapshot: Callable[[], dict],
    get_delay_evidence: Callable[[], dict],
) -> dict:
    """Both tools must be bound to one preauthorized order by the caller.

    The model can choose whether to request extra delay evidence. It cannot
    supply IDs, edit data or write customer-facing facts.
    """
    try:
        intent = _intent(question)
    except Exception:
        # The factual status read can still proceed if intent inference fails.
        intent = "status"
    calls = []
    result = {
        "answer": "I could not verify the current order status. Please try again.",
        "order_id": None, "status": None, "eta_seconds": None, "reason": "UNKNOWN",
        "intent": intent, "tool_calls": calls,
    }
    calls.append("get_order_snapshot")
    try:
        snapshot = get_order_snapshot()
    except PermissionError:
        raise
    except Exception:
        # Tool errors can include SQL or identifiers. Keep them out of replies.
        return result
    if not isinstance(snapshot, dict) or not snapshot.get("id"):
        return result

    state = snapshot.get("status")
    if not isinstance(state, str) or state not in STAGES:
        return result
    result.update(order_id=snapshot["id"], status=state)
    parts = _summary(snapshot)
    if intent == "delay" and state not in TERMINAL:
        calls.append("get_delay_evidence")
        try:
            evidence = get_delay_evidence()
        except PermissionError:
            raise
        except Exception:
            evidence = None
        if isinstance(evidence, dict):
            result["reason"] = classify(snapshot, evidence)
            parts.append(_explanation(result["reason"], evidence))
        else:
            parts.append("I could not verify the delay information.")

    eta = snapshot.get("eta_seconds")
    if _number(eta) and eta >= 0 and not snapshot.get("stale") and state != "CANCELLED":
        result["eta_seconds"] = eta
        if state not in TERMINAL:
            minutes = math.ceil(eta / 60)
            parts.append(f"Estimated delivery in {minutes} minute{'s' if minutes != 1 else ''}.")
    result["answer"] = " ".join(parts)
    return result
