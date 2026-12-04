"""Holds, checkout and orders: the buyer's side."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Query, Response

from app.deps import Buyer, SessionDep, SettingsDep
from app.schemas.base import Page
from app.schemas.orders import CheckoutIn, HoldIn, HoldOut, OrderOut
from app.services import holds, orders

router = APIRouter(tags=["orders"])

# An opaque string from the client, 1 to 255 visible ASCII characters (the IETF draft
# "The Idempotency-Key HTTP Header Field" suggests a UUID).
IdempotencyKey = Annotated[
    str, Header(alias="Idempotency-Key", min_length=1, max_length=255, pattern=r"^[\x21-\x7e]+$")
]


@router.post("/events/{event_id}/holds", response_model=HoldOut, status_code=201)
async def create_hold(
    event_id: uuid.UUID, body: HoldIn, session: SessionDep, settings: SettingsDep, buyer: Buyer
):
    hold, seat_ids = await holds.create_hold(session, settings, buyer, event_id, body.seat_ids)
    return HoldOut(id=hold.id, event_id=event_id, seat_ids=seat_ids, expires_at=hold.expires_at)


@router.delete("/holds/{hold_id}", status_code=204)
async def release_hold(hold_id: uuid.UUID, session: SessionDep, buyer: Buyer) -> Response:
    await holds.release_hold(session, buyer, hold_id)
    return Response(status_code=204)


@router.post("/checkout", response_model=OrderOut, status_code=201)
async def checkout(
    body: CheckoutIn,
    session: SessionDep,
    buyer: Buyer,
    idempotency_key: IdempotencyKey,
):
    return await orders.checkout(session, buyer, body.hold_id, idempotency_key)


@router.get("/orders", response_model=Page[OrderOut])
async def list_orders(
    session: SessionDep,
    buyer: Buyer,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(max_length=500)] = None,
):
    items, next_cursor = await orders.list_orders(session, buyer, limit, cursor)
    return Page[OrderOut](items=items, next_cursor=next_cursor)


@router.get("/orders/{order_id}", response_model=OrderOut)
async def get_order(order_id: uuid.UUID, session: SessionDep, buyer: Buyer):
    return await orders.get_order(session, buyer, order_id)
