"""The declarative base. You don't need to change this file.

The naming convention names every constraint and index (`uq_seats_event_id_label`,
`ck_venues_capacity_positive`), so autogenerate writes those names into migrations and a downgrade
can drop a constraint by name. A CHECK constraint needs a `name=` of its own:
`CheckConstraint("capacity > 0", name="capacity_positive")` becomes `ck_venues_capacity_positive`.
"""

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
