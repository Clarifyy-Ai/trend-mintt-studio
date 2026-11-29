import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.commerce import Commerce, create_router


def test_checkout_needs_owner_approval():
    c = Commerce()
    c.add_to_cart("c1", "mic-1", 2)
    card = c.request_checkout("c1", payment_ref="vault:card_main")
    assert card["kind"] == "purchase" and c.merchant.orders == []
    with pytest.raises(PermissionError):
        c.queue.approve(card["id"], approver="agent", owner=False)
    order = c.queue.approve(card["id"], approver="owner", owner=True)
    assert order["total_inr"] == 8998.0 and order["mock"]


def test_booking_rejects_card_data_and_empty_cart():
    c = Commerce()
    with pytest.raises(ValueError):
        c.request_booking("hotel", {"card_number": "4111111111111111"})
    with pytest.raises(ValueError):
        c.request_checkout("empty")


def test_router():
    com = Commerce()
    app = FastAPI()
    app.include_router(create_router(com))
    cl = TestClient(app)
    assert cl.get("/api/commerce/search", params={"q": "stand"}).json()["results"][0]["sku"] == "stand-1"
    cl.post("/api/commerce/carts/k/items", json={"sku": "stand-1"})
    aid = cl.post("/api/commerce/carts/k/checkout").json()["approval"]["id"]
    assert cl.post(f"/api/commerce/approvals/{aid}/approve").status_code == 403
    assert com.merchant.orders == []
