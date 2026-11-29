"""Commerce: shopping, booking and concierge flows.

Searching and building a cart never wait. Checkout and bookings are ALWAYS purchase approval cards;
the mock merchant only records an order after explicit owner approval. No real payment is processed
and no card data is accepted: payment is referenced by an opaque vault name only.
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel

from tmi.owner_gate import ApprovalQueue, approval_routes
from tmi.store.records import collection

class CartItemIn(BaseModel):
    sku: str = ""
    quantity: int = 1


_CARD_FIELDS = ("card", "card_number", "cvv", "cvc", "pan", "expiry")


class MockMerchant:
    name = "mock"
    CATALOG = [
        {"sku": "stand-1", "title": "Laptop stand", "price_inr": 1999.0},
        {"sku": "mic-1", "title": "USB microphone", "price_inr": 4499.0},
        {"sku": "light-1", "title": "Ring light", "price_inr": 2499.0},
    ]

    def __init__(self) -> None:
        self.orders: list[dict] = []

    def search(self, query: str) -> list[dict]:
        q = query.lower()
        return [i for i in self.CATALOG if q in i["title"].lower()] or ([] if q else list(self.CATALOG))

    def place_order(self, items: list[dict], total: float) -> dict:
        order = {"order_id": "ord_" + uuid.uuid4().hex[:10], "items": items, "total_inr": total, "mock": True}
        self.orders.append(order)
        return order

    def book(self, kind: str, details: dict) -> dict:
        b = {"booking_id": "bk_" + uuid.uuid4().hex[:10], "kind": kind, "details": details, "mock": True}
        self.orders.append(b)
        return b


class Commerce:
    def __init__(self, merchant=None, queue: ApprovalQueue | None = None, *, persist: bool = False,
                 url: str | None = None) -> None:
        self.merchant = merchant or MockMerchant()
        self.queue = queue or ApprovalQueue()
        self.carts: dict[str, list] = collection("commerce.cart", persist, url=url)
        self.queue.register_resumer("commerce.checkout",
                                    lambda a, c: self.merchant.place_order(c["items"], c["total"]))
        self.queue.register_resumer("commerce.book.*", lambda a, c: self.merchant.book(c["kind"], a))

    def search(self, query: str) -> list[dict]:
        return self.merchant.search(query)

    def add_to_cart(self, cart_id: str, sku: str, quantity: int = 1) -> list:
        item = next((i for i in self.merchant.CATALOG if i["sku"] == sku), None)
        if not item or quantity < 1:
            raise ValueError("unknown item or bad quantity")
        self.carts.setdefault(cart_id, []).append({**item, "quantity": int(quantity)})
        self.carts.save(cart_id)
        return self.carts[cart_id]

    def total(self, cart_id: str) -> float:
        return round(sum(i["price_inr"] * i["quantity"] for i in self.carts.get(cart_id, [])), 2)

    def request_checkout(self, cart_id: str, payment_ref: str = "") -> dict:
        cart = self.carts.get(cart_id) or []
        if not cart:
            raise ValueError("cart is empty")
        total = self.total(cart_id)
        items = [dict(i) for i in cart]
        return self.queue.request(
            kind="purchase", tool="commerce.checkout",
            args={"items": [f"{i['quantity']} x {i['title']}" for i in items], "total_inr": total,
                  "payment_ref": payment_ref},
            executor=lambda a: self.merchant.place_order(items, total),
            title=f"Buy {len(items)} item(s) for INR {total:,.2f}", level="high",
            estimate_usd=total / 84.0, reasons=["Purchase with the owner's money."],
            context={"items": items, "total": total})

    def request_booking(self, kind: str, details: dict) -> dict:
        if any(k.lower() in _CARD_FIELDS for k in details):
            raise ValueError("card details are never accepted; use a vault payment reference")
        return self.queue.request(kind="purchase", tool=f"commerce.book.{kind}", args=dict(details),
                                  executor=lambda a: self.merchant.book(kind, a),
                                  title=f"Book {kind}", level="high", reasons=["Booking commits the owner."],
                                  context={"kind": kind})


def create_router(commerce: Commerce, owner_check=None, prefix: str = "/api/commerce"):
    from fastapi import APIRouter, HTTPException

    r = APIRouter(prefix=prefix, tags=["commerce"])

    @r.get("/search")
    def search(q: str = ""):
        return {"results": commerce.search(q)}

    @r.get("/carts/{cid}")
    def cart(cid: str):
        return {"cart": list(commerce.carts.get(cid, [])), "total_inr": commerce.total(cid)}

    @r.post("/carts/{cid}/items")
    def add(cid: str, body: CartItemIn):
        try:
            return {"cart": commerce.add_to_cart(cid, body.sku, body.quantity),
                    "total_inr": commerce.total(cid)}
        except ValueError as ex:
            raise HTTPException(422, str(ex))

    @r.post("/carts/{cid}/checkout")
    def checkout(cid: str, body: dict | None = None):
        try:
            return {"status": "approval_required",
                    "approval": commerce.request_checkout(cid, (body or {}).get("payment_ref", ""))}
        except ValueError as ex:
            raise HTTPException(422, str(ex))

    @r.post("/bookings")
    def book(body: dict):
        try:
            return {"status": "approval_required",
                    "approval": commerce.request_booking(body.get("kind", "table"), body.get("details", {}))}
        except ValueError as ex:
            raise HTTPException(422, str(ex))

    approval_routes(r, commerce.queue, owner_check)
    return r
