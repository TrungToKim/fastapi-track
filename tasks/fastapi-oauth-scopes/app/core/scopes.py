"""The scopes of the Tickets API and what each role may hold. You don't need to change this file.

A scope is a permission written into the access token: "this token may read events". A role is what
the user is. The token's scopes are a *ceiling* that the user chose at login (a reporting script
asks only for `reports:read`); the role is checked again on every request, so a token never gives
more than the user's role allows today.
"""

SCOPES: dict[str, str] = {
    "events:read": "Read events",
    "events:write": "Create and delete your events",
    "bookings:read": "See your bookings",
    "bookings:write": "Book seats",
    "reports:read": "See the sales of your events",
}

ROLE_SCOPES: dict[str, frozenset[str]] = {
    "buyer": frozenset({"events:read", "bookings:read", "bookings:write"}),
    "organiser": frozenset({"events:read", "events:write", "reports:read"}),
}
