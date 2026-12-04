"""Checkout (hold -> paid order) with an Idempotency-Key, and reading your orders.

Idempotency: the first request with a key creates the order and stores the key and the hash of
the body with it. A retry with the same key and body gets the same order back (the same response);
the same key with another body is a client bug (422). Two requests with one key at the same
moment: a transaction-level advisory lock on (buyer, key) makes the second wait for the first, then
find its order. The UNIQUE (buyer_id, idempotency_key) is the backstop.
"""

import hashlib
import json
import uuid
from datetime import datetime

from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cursor import BadCursor, decode_cursor, encode_cursor
from app.core.errors import ConflictError, NotFoundError, RuleError
from app.models import Hold, HoldSeat, Order, OrderItem, Seat, User
from app.schemas.orders import OrderOut, TicketOut
from app.services.holds import as_uuid, db_clock, on_sale_event, refuse_unless_active


def request_hash(hold_id: str) -> str:
    body = json.dumps({"holdId": str(hold_id)}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


async def _orders_out(session: AsyncSession, orders: list[Order]) -> list[OrderOut]:
    """The orders with their tickets: one query for the tickets of every order."""
    rows = (
        await session.execute(
            select(OrderItem, Seat)
            .join(Seat, Seat.id == OrderItem.seat_id)
            .where(OrderItem.order_id.in_([o.id for o in orders]))
            .order_by(Seat.section, Seat.row, Seat.number)
        )
    ).all()
    tickets: dict[uuid.UUID, list[TicketOut]] = {o.id: [] for o in orders}
    for item, seat in rows:
        tickets[item.order_id].append(
            TicketOut(
                id=item.id,
                seat_id=seat.id,
                section=seat.section,
                row=seat.row,
                number=seat.number,
                price_cents=item.price_cents,
            )
        )
    return [
        OrderOut(
            id=o.id,
            event_id=o.event_id,
            status="paid",
            total_cents=o.total_cents,
            created_at=o.created_at,
            tickets=tickets[o.id],
        )
        for o in orders
    ]


async def _order_out(session: AsyncSession, order: Order) -> OrderOut:
    [out] = await _orders_out(session, [order])
    return out


async def checkout(session: AsyncSession, buyer: User, hold_ref: str, key: str) -> OrderOut:
    hold_id = as_uuid(hold_ref)
    if hold_id is None:  # can't be a hold of ours: an id that doesn't exist
        raise NotFoundError(f"Hold {hold_ref} not found")
    try:
        return await _checkout(session, buyer, hold_id, key)
    except IntegrityError:  # the UNIQUE backstop: a seat was sold meanwhile
        raise ConflictError("Some of these seats were sold meanwhile", slug="seats-taken") from None


async def _checkout(session: AsyncSession, buyer: User, hold_id: uuid.UUID, key: str) -> OrderOut:
    digest = request_hash(str(hold_id))
    async with session.begin():
        # Serialises requests with the same (buyer, key); other keys don't wait.
        await session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(f"{buyer.id}:{key}", 0)))
        )
        existing = await session.scalar(
            select(Order).where(Order.buyer_id == buyer.id, Order.idempotency_key == key)
        )
        if existing is not None:
            if existing.request_hash != digest:
                raise RuleError(
                    "This Idempotency-Key was used for another request",
                    slug="idempotency-key-reused",
                )
            return await _order_out(session, existing)  # the same response, replayed

        hold = await session.scalar(
            select(Hold).where(Hold.id == hold_id, Hold.buyer_id == buyer.id).with_for_update()
        )
        if hold is None:  # never existed, or someone else's
            raise NotFoundError(f"Hold {hold_id} not found")
        # Released, or checked out with another key (the same key was replayed above): 409.
        refuse_unless_active(hold)
        # Lock the seats AND the hold's seat rows: a new hold that frees them after expiry must
        # wait for us, or we see its delete (no rows left). Only then check the expiry, with the
        # clock as it is now: the locks may have taken a while.
        seats = (
            await session.scalars(
                select(Seat)
                .join(HoldSeat, HoldSeat.seat_id == Seat.id)
                .where(HoldSeat.hold_id == hold.id)
                .order_by(Seat.id)
                .with_for_update()
            )
        ).all()
        await on_sale_event(session, hold.event_id)
        if not seats or hold.expires_at <= await db_clock(session):
            raise ConflictError("The hold has expired", slug="hold-expired")
        # The price comes from the database, never from the request.
        order = Order(
            buyer_id=buyer.id,
            event_id=hold.event_id,
            idempotency_key=key,
            request_hash=digest,
            status="paid",
            total_cents=sum(s.price_cents for s in seats),
        )
        session.add(order)
        await session.flush()
        session.add_all(
            OrderItem(order_id=order.id, seat_id=s.id, price_cents=s.price_cents) for s in seats
        )
        hold.status = "used"  # the row stays: a late checkout is told hold-used
        await session.execute(delete(HoldSeat).where(HoldSeat.hold_id == hold.id))
        await session.flush()
        await session.refresh(order, ["created_at"])
        return await _order_out(session, order)


async def get_order(session: AsyncSession, buyer: User, order_id: uuid.UUID) -> OrderOut:
    order = await session.scalar(
        select(Order).where(Order.id == order_id, Order.buyer_id == buyer.id)
    )
    if order is None:  # someone else's order is "not found" too
        raise NotFoundError(f"Order {order_id} not found")
    out = await _order_out(session, order)
    await session.commit()
    return out


async def list_orders(
    session: AsyncSession, buyer: User, limit: int, cursor: str | None
) -> tuple[list[OrderOut], str | None]:
    """The buyer's orders, newest first, keyset-paginated by (created_at, id) descending."""
    query = (
        select(Order)
        .where(Order.buyer_id == buyer.id)
        .order_by(Order.created_at.desc(), Order.id.desc())
        .limit(limit + 1)
    )
    if cursor is not None:
        created, last_id = decode_cursor(cursor, 2)
        try:
            key = (datetime.fromisoformat(created), uuid.UUID(last_id))
        except (TypeError, ValueError):
            raise BadCursor("The cursor is not valid") from None
        query = query.where(tuple_(Order.created_at, Order.id) < key)
    orders = list((await session.scalars(query)).all())
    page, more = orders[:limit], len(orders) > limit
    items = await _orders_out(session, page) if page else []
    await session.commit()
    next_cursor = (
        encode_cursor([page[-1].created_at.isoformat(), str(page[-1].id)]) if more else None
    )
    return items, next_cursor
