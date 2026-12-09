"""The scopes of the Tickets API and what each role may hold. You don't need to change this file."""

SCOPES: dict[str, str] = {
    "venues:write": "Add venues",
    "events:write": "Create events with seats",
    "reports:read": "See the sales of your events",
    "bookings:read": "See your bookings",
    "bookings:write": "Book seats",
}

ROLE_SCOPES: dict[str, frozenset[str]] = {
    "organiser": frozenset({"venues:write", "events:write", "reports:read"}),
    "buyer": frozenset({"bookings:read", "bookings:write"}),
}
