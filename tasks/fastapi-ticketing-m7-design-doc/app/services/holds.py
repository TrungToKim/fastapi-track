"""Holds: a buyer claims seats for HOLD_MINUTES, all of them or none.

Never oversell: the seats are locked (SELECT ... FOR UPDATE, in id order so two holds can't
deadlock) before anything is checked. A second request for any of those seats waits until the
first commits, then sees them taken. UNIQUE (seat_id) on hold_seats and on order_items is the
backstop: even a bug here can't give a seat to two people.

Lazy expiry: there is no job that ends holds. A hold whose expires_at has passed is ignored when
seats are shown, and its rows are deleted by the next hold that wants those seats.

A released or checked-out hold keeps its row (status released or used) but loses its hold_seats
rows, so only active holds have seats, and a late request can be told what happened.
"""

import uuid
from datetime import datetime, timedelta

from sqlalchemy import delete, exists, func, select, union
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, RuleError
from app.models import Event, Hold, HoldSeat, OrderItem, Seat, User


def as_uuid(value: str) -> uuid.UUID | None:
    """An id from a client, or None if it can't be one of ours (ids are opaque to clients)."""
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


async def db_clock(session: AsyncSession) -> datetime:
    """The database's current time (clock_timestamp(): now, not when the transaction began)."""
    value = await session.scalar(select(func.clock_timestamp()))
    assert value is not None
    return value


def live_hold_exists(seat_id_column):  # type: ignore[no-untyped-def]
    """SQL: the seat is in a hold that hasn't expired."""
    return exists().where(
        HoldSeat.seat_id == seat_id_column,
        HoldSeat.hold_id == Hold.id,
        Hold.expires_at > func.clock_timestamp(),
    )


def sold_exists(seat_id_column):  # type: ignore[no-untyped-def]
    return exists().where(OrderItem.seat_id == seat_id_column)


async def on_sale_event(session: AsyncSession, event_id: uuid.UUID) -> Event:
    """A published event that hasn't started. FOR SHARE: a cancel waits until this sale is done."""
    event = await session.scalar(
        select(Event).where(Event.id == event_id).with_for_update(read=True)
    )
    if event is None or event.status == "draft":
        raise NotFoundError(f"Event {event_id} not found")
    if event.status != "published" or event.starts_at <= await db_clock(session):
        raise ConflictError("This event is not on sale", slug="not-on-sale")
    return event


async def create_hold(
    session: AsyncSession,
    settings: Settings,
    buyer: User,
    event_id: uuid.UUID,
    wanted: list[str],
) -> tuple[Hold, list[uuid.UUID]]:
    parsed = [as_uuid(s) for s in wanted]
    seat_ids = [s for s in parsed if s is not None]
    try:
        async with session.begin():
            await on_sale_event(session, event_id)
            seats = (
                await session.scalars(
                    select(Seat.id)
                    .where(Seat.id.in_(seat_ids), Seat.event_id == event_id)
                    .order_by(Seat.id)
                    .with_for_update()
                )
            ).all()
            if len(seats) != len(wanted):
                raise RuleError(
                    "Some of these seats are not seats of this event", slug="seat-not-in-event"
                )
            # Lazy expiry: free these seats from holds that are over.
            await session.execute(
                delete(HoldSeat).where(
                    HoldSeat.seat_id.in_(seat_ids),
                    HoldSeat.hold_id.in_(
                        select(Hold.id).where(Hold.expires_at <= func.clock_timestamp())
                    ),
                )
            )
            taken = (
                await session.scalars(
                    union(
                        select(HoldSeat.seat_id).where(HoldSeat.seat_id.in_(seat_ids)),
                        select(OrderItem.seat_id).where(OrderItem.seat_id.in_(seat_ids)),
                    )
                )
            ).all()
            if taken:
                raise ConflictError(
                    f"{len(taken)} of these seats are held or sold", slug="seats-taken"
                )
            hold = Hold(
                buyer_id=buyer.id,
                event_id=event_id,
                expires_at=func.now() + timedelta(minutes=settings.hold_minutes),
            )
            session.add(hold)
            await session.flush()
            session.add_all(HoldSeat(hold_id=hold.id, seat_id=s) for s in seat_ids)
            await session.flush()
            await session.refresh(hold, ["expires_at"])
    except IntegrityError:  # the UNIQUE backstop: another hold got a seat first
        raise ConflictError("Some of these seats are held or sold", slug="seats-taken") from None
    return hold, sorted(seat_ids)


def refuse_unless_active(hold: Hold) -> None:
    """409 for a hold that was released or checked out: it is yours, but its state forbids it."""
    if hold.status == "released":
        raise ConflictError("This hold was released", slug="hold-released")
    if hold.status == "used":
        raise ConflictError("This hold was checked out already", slug="hold-used")


async def release_hold(session: AsyncSession, buyer: User, hold_id: uuid.UUID) -> None:
    async with session.begin():
        hold = await session.scalar(
            select(Hold).where(Hold.id == hold_id, Hold.buyer_id == buyer.id).with_for_update()
        )
        if hold is None:  # never existed, or someone else's
            raise NotFoundError(f"Hold {hold_id} not found")
        refuse_unless_active(hold)
        hold.status = "released"
        await session.execute(delete(HoldSeat).where(HoldSeat.hold_id == hold.id))
