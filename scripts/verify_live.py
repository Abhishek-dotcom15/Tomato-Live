"""Run the public grading flow with isolated synthetic actors. No direct DB access."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import json
import os
import time
from uuid import uuid4

import httpx

from simulate import signed_payment

LIVE = "https://tomato-live-backend-lilac.vercel.app"
POINT = {"lat":12.9716, "lng":77.5946}


def check(value, message):
    if not value:
        raise RuntimeError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--operator-file", type=Path, help="Optional operator JWT for the official demo only")
    parser.add_argument("--report", type=Path, default=Path("reports/public-flow.json"))
    options = parser.parse_args()
    base = "http://127.0.0.1:8000" if options.local else LIVE
    secret = os.environ["PAYMENT_WEBHOOK_SECRET"].encode()
    checks = []

    def passed(item):
        print("PASS", item, flush=True)
        checks.append(item)

    with httpx.Client(base_url=base, trust_env=False, timeout=18) as client:
        def call(path, actor=None, body=None, expected=200, headers=None, method=None, **kwargs):
            hd = dict(headers or {})
            if actor:
                hd["Authorization"] = "Bearer " + actor["token"]
            if body is not None:
                kwargs["json"] = body
            verb = method or ("POST" if kwargs else "GET")
            resp = client.request(verb, "/api/" + path, headers=hd, **kwargs)
            if resp.status_code != expected:
                raise RuntimeError(f"{verb} {path.split('/')[0]} returned {resp.status_code}, expected {expected}")
            payload = resp.json()
            if expected >= 400:
                check({"code","message","request_id"} <= payload["error"].keys(), "Invalid error response")
            return payload

        def seed():
            result = call("eval/actors", body={"riders":2,"restaurants":1,"customers":2,
                                                "near":POINT,"rider_capacity":2})
            return (*result["riders"], result["restaurants"][0], *result["customers"])

        def ping(rider, dy):
            call(f"riders/{rider['id']}/location", rider, {**POINT,"lat":POINT["lat"]+dy})

        def inbox(rider):
            return call(f"riders/{rider['id']}/offers",rider)["offers"]

        def wait_offer(rider, oid):
            for _ in range(24):
                for item in inbox(rider):
                    if item["order_id"] == oid:
                        return f"riders/{rider['id']}/offers/{item['offer_id']}/accept"
                time.sleep(.25)
            raise RuntimeError("No offer for expected rider")

        def place(c, shop, key):
            return call("orders", c, {"restaurant_id":shop["id"], "dropoff":{**POINT,"lat":POINT["lat"]+.004}},
                        201, {"Idempotency-Key":key})

        def status(order, who, state, expected=200):
            return call(f"orders/{order['id']}/status",who,{"status":state},expected)

        def ready(order, shop):
            call("payments/webhook", **signed_payment(order, secret))
            status(order,shop,"ACCEPTED")
            status(order,shop,"READY")

        def question(c, order, q="why is it late?", expected=200):
            return call("support/ask",c,{"order_id":order["id"],"question":q},expected)

        for path in ("/", "/docs", "/openapi.json", "/health"):
            check(client.get(path).status_code == 200, "Cannot open "+path)
        passed("Unauthenticated home, docs, schema and health")
        r1,r2,shop,c,other = seed()
        ping(r1,.001)
        ping(r2,.009)
        key = uuid4().hex
        with ThreadPoolExecutor(5) as pool:
            orders = list(pool.map(lambda _:place(c,shop,key), range(5)))
        order = orders[0]
        check(all(o == order for o in orders),"Retry created a second order")
        path = "orders/" + order["id"]
        call(path,other,expected=404)
        call(path+"/track",other,expected=404)
        question(other,order,expected=404)
        call(f"riders/{r1['id']}/location",r2,POINT,403)
        status(order,shop,"ACCEPTED",409)
        status(order,shop,"DELIVERED",409)
        passed("Concurrent idempotency, role, ownership and unpaid transition guards")
        signed = signed_payment(order,secret)
        call("payments/webhook",expected=401,headers=signed["headers"],content=signed["content"]+b" ")
        call("payments/webhook",**signed)
        call("payments/webhook",expected=409,**signed)
        status(order,shop,"ACCEPTED")
        status(order,shop,"READY")
        passed("Exact signed bytes, no forged or repeated settlement")
        first = wait_offer(r1,order["id"])
        check(not inbox(r2),"Wrong rider got first offer")
        started = time.monotonic()
        if options.operator_file:
            check(not options.local,"Never send an operator token to a different host")
            ops = call("admin/delays",{"token":options.operator_file.read_text().strip()})
            check(any(item["order_id"]==order["id"] for item in ops["orders"]),"Missing admin classification")
            passed("Administrator delay view")
        call("admin/delays",c,expected=403)
        # No open stream, request or polling client while the deadline passes.
        time.sleep(30.5)
        call(first,r1,{},409)
        second = wait_offer(r2, order["id"])
        check(not inbox(r1),"Expired offer still visible")
        with ThreadPoolExecutor(5) as pool:
            def attempt(_):
                return client.post("/api/"+second,headers={"Authorization":"Bearer "+r2["token"]}).status_code
            results = sorted(pool.map(attempt, range(5)))
        check(results == [200,409,409,409,409],"Unexpected offer race result")
        passed("Nearest selection, unattended timeout, handoff and one winner from five concurrent requests")
        status(order,r2,"PICKED_UP")
        ping(r2,.003)
        current = call(path,c)
        reply = question(c,order,"where is my order?")
        check(reply["status"]=="PICKED_UP" and reply["eta_seconds"]==current["eta_seconds"],"Grounding mismatch")
        check("get_delay_evidence" in question(c,order)["tool_calls"],"Missing support tool")
        passed("Both support questions use the assigned order")
        stale_at = time.monotonic()+61
        # Spend the offline interval testing batch routing and the actor-specific rate limit.
        limited_since = time.monotonic()
        for _ in range(28):
            question(c,order)
        question(c,order,expected=429)
        side = place(other,shop,uuid4().hex)
        question(other,side)
        status(side,other,"CANCELLED")
        passed("Rate limiting, second customer isolation and cancellation")
        rider,_,cafe,left,right = seed()
        ping(rider,.055)
        one,two = place(left,cafe,"1"),place(right,cafe,"2")
        ready(one,cafe)
        time.sleep(1)
        check(not inbox(rider),"Outside base radius yet eligible without surge")
        ready(two,cafe)
        for o in (one,two):
            accept = wait_offer(rider,o["id"])
            call(accept,rider,{})
        a = call("orders/"+one["id"],left)
        b = call("orders/"+two["id"],right)
        check(a["surge"] and b["surge"] and a["route_id"] and a["route_id"]==b["route_id"]
              and {a["stop_no"],b["stop_no"]}=={1,2},"Expected surge with two stops")
        for o in sorted([a,b],key=lambda row: row["stop_no"]):
            status(o,rider,"PICKED_UP")
            status(o,rider,"DELIVERED")
        passed("Two orders expand the radius for one distant rider and share a two-stop route")
        time.sleep(max(0, max(stale_at, limited_since+61) - time.monotonic()))
        check(call(path,c)["stale"],"Rider should be stale after 60 seconds")
        check(question(c,order)["reason"]=="LOCATION_STALE","Missing signal should be observable")
        ping(r2,.004)
        check(not call(path,c)["stale"],"Ping did not restore freshness")
        end = status(order,r2,"DELIVERED")
        check(end["eta_seconds"]==0 and end["rider"] is None,"Terminal location leaked")
        passed("Rate window reset, 60-second silence, recovery, delivery and tracking closure")
        report = {"base_url":base, "verdict":"PASS", "checks":checks,
                  "elapsed_after_first_offer":round(time.monotonic()-started,2)}
        options.report.parent.mkdir(parents=True, exist_ok=True)
        options.report.write_text(json.dumps(report,indent=2)+"\n",encoding="utf8")


if __name__ == "__main__":
    main()
