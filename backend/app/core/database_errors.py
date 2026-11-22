"""Narrow classification of confirmed database connection failures."""

from sqlalchemy.exc import DBAPIError


def is_confirmed_database_disconnect(error: Exception) -> bool:
    """Return true only for a driver-confirmed disconnect or SQLSTATE class 08."""
    if not isinstance(error, DBAPIError):
        return False
    if error.connection_invalidated:
        return True
    sqlstate = getattr(error.orig, "sqlstate", None) or getattr(error.orig, "pgcode", None)
    return isinstance(sqlstate, str) and sqlstate.startswith("08")
