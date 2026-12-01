"""Persistent coordination of operations which must run exclusively."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from sqlalchemy import Connection, text

if TYPE_CHECKING:
    from turnix.database import Database

OperationKind = Literal["ingest", "backup", "deploy"]
TerminalState = Literal["succeeded", "failed"]
Identifier = re.compile(r"[A-Za-z0-9._:-]{1,64}")


class OperationsNeedRecovery(RuntimeError):
    """An interrupted operation needs an explicit resolution."""


def mark_abandoned(connection: Connection) -> None:
    """Mark work interrupted after its database lock is no longer held."""
    with connection.begin():
        connection.execute(
            text("""
            UPDATE turnix_operations
               SET state = 'recovery_required', outcome = 'interrupted'
             WHERE state = 'running'
            """)
        )


def reconcile_abandoned(connection: Connection) -> None:
    """Block subsequent work when the previous lock owner disappeared."""
    mark_abandoned(connection)
    with connection.begin():
        blocked = connection.scalar(
            text("SELECT 1 FROM turnix_operations WHERE state = 'recovery_required' LIMIT 1")
        )
    if blocked:
        raise OperationsNeedRecovery("An interrupted operation needs recovery.")


@dataclass(slots=True)
class Reservation:
    """An active operation on the database connection that holds the lock."""

    connection: Connection
    operation_id: str
    successful: bool = True

    def heartbeat(self) -> None:
        """Record progress on the active operation."""
        with self.connection.begin():
            self.connection.execute(
                text("""
                UPDATE turnix_operations SET heartbeat_at_utc = UTC_TIMESTAMP(6)
                 WHERE operation_id = :id AND state = 'running'
                """),
                {"id": self.operation_id},
            )


class OperationCoordinator:
    """Arbitrate critical work using a MariaDB lock and a persistent ledger."""

    def __init__(self, database: Database) -> None:
        self.database = database

    def request(self, operation_id: str, kind: OperationKind, owner: str) -> None:
        """Record an idempotent request and reject reuse for another operation."""
        if not Identifier.fullmatch(operation_id) or not Identifier.fullmatch(owner):
            raise ValueError("Invalid operation identifier or owner.")
        with self.database.engine.begin() as connection:
            connection.execute(
                text("""
                INSERT INTO turnix_operations (operation_id, kind, owner, state, requested_at_utc)
                VALUES (:id, :kind, :owner, 'queued', UTC_TIMESTAMP(6))
                ON DUPLICATE KEY UPDATE operation_id = operation_id
                """),
                {"id": operation_id, "kind": kind, "owner": owner},
            )
            row = connection.execute(
                text("SELECT kind, owner FROM turnix_operations WHERE operation_id = :id"),
                {"id": operation_id},
            ).one()
            if (row.kind, row.owner) != (kind, owner):
                raise ValueError("The operation identifier already has a different request.")

    @contextmanager
    def reserve(self, operation_id: str, timeout: int = 0) -> Iterator[Reservation | None]:
        """Run a queued operation once, or leave it queued when the lock is busy."""
        if not 0 <= timeout <= 10:
            raise ValueError("Choose an operation lock timeout between 0 and 10 seconds.")
        with self.database.lock("operations", timeout) as connection:
            if connection is None:
                yield None
                return
            reconcile_abandoned(connection)
            with connection.begin():
                result = connection.execute(
                    text("""
                    UPDATE turnix_operations
                       SET state = 'running', started_at_utc = UTC_TIMESTAMP(6),
                           heartbeat_at_utc = UTC_TIMESTAMP(6)
                     WHERE operation_id = :id AND state = 'queued'
                    """),
                    {"id": operation_id},
                )
            if result.rowcount != 1:
                yield None
                return
            reservation = Reservation(connection, operation_id)
            yield reservation
            state = "succeeded" if reservation.successful else "failed"
            with connection.begin():
                connection.execute(
                    text("""
                    UPDATE turnix_operations
                       SET state = :state, outcome = :outcome,
                           heartbeat_at_utc = UTC_TIMESTAMP(6), finished_at_utc = UTC_TIMESTAMP(6)
                     WHERE operation_id = :id AND state = 'running'
                    """),
                    {
                        "id": operation_id,
                        "state": state,
                        "outcome": "completed" if reservation.successful else "operation_failed",
                    },
                )

    def expire(self, operation_id: str, *, cancelled: bool = False) -> None:
        """Close a request that never acquired the lock."""
        with self.database.engine.begin() as connection:
            connection.execute(
                text("""
                UPDATE turnix_operations
                   SET state = 'failed', outcome = :outcome, finished_at_utc = UTC_TIMESTAMP(6)
                 WHERE operation_id = :id AND state = 'queued'
                """),
                {"id": operation_id, "outcome": "cancelled" if cancelled else "wait_timeout"},
            )

    def recover(self, operation_id: str, state: TerminalState) -> bool:
        """Close an interrupted operation after an operator reconciles its effects."""
        with self.database.lock("operations", 0) as connection:
            if connection is None:
                return False
            mark_abandoned(connection)
            with connection.begin():
                result = connection.execute(
                    text("""
                    UPDATE turnix_operations
                       SET state = :state, outcome = 'operator_reviewed',
                           finished_at_utc = UTC_TIMESTAMP(6)
                     WHERE operation_id = :id AND state = 'recovery_required'
                    """),
                    {"id": operation_id, "state": state},
                )
            return result.rowcount == 1
