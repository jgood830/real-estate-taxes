"""Lookup of the counties this app can read."""

from .counties import SPECS

BY_KEY = {s.key: s for s in SPECS}


def all_counties():
    return list(SPECS)


def get(key):
    """The spec for a county key, or None when the key is not one we support."""
    return BY_KEY.get(key)
