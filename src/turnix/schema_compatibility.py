"""Check the database contract without altering it."""

from sqlalchemy import Connection, text

RUNTIME_LEVEL = 7


def schema_compatible(connection: Connection) -> bool:
    """Check that the schema satisfies this runtime's compatibility level."""
    row = connection.execute(
        text("SELECT schema_level, minimum_runtime_level FROM turnix_schema WHERE id = 1")
    ).one_or_none()
    if row is None:
        return False
    schema_level, minimum_runtime_level = map(int, row)
    return minimum_runtime_level <= RUNTIME_LEVEL <= schema_level
