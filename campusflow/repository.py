from __future__ import annotations

import sqlite3
from pathlib import Path

from .domain import Event, Registration, RegistrationStatus


class SQLiteCampusFlowRepository:
    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self.connection = sqlite3.connect(str(db_path))
        self.connection.row_factory = sqlite3.Row
        self._create_schema()

    def _create_schema(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                capacity INTEGER NOT NULL,
                owner_id TEXT NOT NULL,
                is_popular BOOLEAN NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS registrations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id INTEGER NOT NULL,
                user_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'ACTIVE',
                is_priority BOOLEAN NOT NULL DEFAULT 0,
                FOREIGN KEY(event_id) REFERENCES events(id)
            );
            """
        )
        try:
            self.connection.execute(
                "ALTER TABLE events ADD COLUMN is_popular BOOLEAN NOT NULL DEFAULT 0"
            )
            self.connection.commit()
        except sqlite3.OperationalError:
            pass
        try:
            self.connection.execute(
                "ALTER TABLE registrations ADD COLUMN is_priority BOOLEAN NOT NULL DEFAULT 0"
            )
            self.connection.commit()
        except sqlite3.OperationalError:
            pass

    def create_event(
        self, title: str, capacity: int, owner_id: str, is_popular: bool = False
    ) -> Event:
        cursor = self.connection.execute(
            "INSERT INTO events(title, capacity, owner_id, is_popular) "
            "VALUES (?, ?, ?, ?)",
            (title, capacity, owner_id, 1 if is_popular else 0),
        )
        self.connection.commit()
        return Event(int(cursor.lastrowid), title, capacity, owner_id, is_popular)

    def get_event(self, event_id: int) -> Event | None:
        row = self.connection.execute(
            "SELECT id, title, capacity, owner_id, is_popular "
            "FROM events WHERE id = ?",
            (event_id,),
        ).fetchone()
        if row is None:
            return None
        return Event(
            row["id"],
            row["title"],
            row["capacity"],
            row["owner_id"],
            bool(row["is_popular"]),
        )

    def list_events(self) -> list[Event]:
        rows = self.connection.execute(
            "SELECT id, title, capacity, owner_id, is_popular "
            "FROM events ORDER BY id"
        ).fetchall()
        return [
            Event(
                r["id"],
                r["title"],
                r["capacity"],
                r["owner_id"],
                bool(r["is_popular"]),
            )
            for r in rows
        ]

    def add_registration(
        self,
        event_id: int,
        user_id: str,
        status: RegistrationStatus = RegistrationStatus.ACTIVE,
        at_front_of_waitlist: bool = False,
        is_priority: bool = False,
    ) -> Registration:
        priority_val = 1 if is_priority else 0
        if at_front_of_waitlist and status == RegistrationStatus.WAITLISTED:
            # To insert priority users at the front of the waitlist while maintaining
            # FIFO among themselves, we want to insert *after* the last priority
            # waitlisted user (or before the first non-priority waitlisted user).
            # Let's find the first non-priority waitlisted registration:
            target_row = self.connection.execute(
                """
                SELECT id FROM registrations
                WHERE event_id = ? AND status = 'WAITLISTED'
                AND is_priority = 0
                ORDER BY id ASC LIMIT 1
                """,
                (event_id,),
            ).fetchone()

            if target_row is not None:
                target_id = target_row["id"]
                self.connection.execute(
                    "UPDATE registrations SET id = id + 1 "
                    "WHERE event_id = ? AND id >= ?",
                    (event_id, target_id),
                )
                self.connection.execute(
                    """
                    INSERT INTO registrations(
                        id, event_id, user_id, status, is_priority
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (target_id, event_id, user_id, status.value, priority_val),
                )
            else:
                # No non-priority waitlisted registrations.
                # If there are existing priority waitlisted registrations,
                # we want to append *after* them (i.e. normal insert at end).
                # If no waitlisted registrations at all, normal insert.
                self.connection.execute(
                    """
                    INSERT INTO registrations(
                        event_id, user_id, status, is_priority
                    )
                    VALUES (?, ?, ?, ?)
                    """,
                    (event_id, user_id, status.value, priority_val),
                )
        else:
            self.connection.execute(
                """
                INSERT INTO registrations(
                    event_id, user_id, status, is_priority
                )
                VALUES (?, ?, ?, ?)
                """,
                (event_id, user_id, status.value, priority_val),
            )
        self.connection.commit()
        return Registration(event_id, user_id, status)

    def count_registrations(
        self, event_id: int, status: RegistrationStatus | None = None
    ) -> int:
        if status:
            row = self.connection.execute(
                "SELECT COUNT(*) AS count FROM registrations "
                "WHERE event_id = ? AND status = ?",
                (event_id, status.value),
            ).fetchone()
        else:
            row = self.connection.execute(
                "SELECT COUNT(*) AS count FROM registrations "
                "WHERE event_id = ?",
                (event_id,),
            ).fetchone()
        return int(row["count"])

    def has_registration(self, event_id: int, user_id: str) -> bool:
        row = self.connection.execute(
            "SELECT 1 FROM registrations "
            "WHERE event_id = ? AND user_id = ? LIMIT 1",
            (event_id, user_id),
        ).fetchone()
        return row is not None

    def remove_registration(self, event_id: int, user_id: str) -> bool:
        cursor = self.connection.execute(
            "DELETE FROM registrations "
            "WHERE event_id = ? AND user_id = ?",
            (event_id, user_id),
        )
        self.connection.commit()
        return cursor.rowcount > 0

    def list_registrations(self, event_id: int) -> list[Registration]:
        rows = self.connection.execute(
            "SELECT event_id, user_id, status FROM registrations "
            "WHERE event_id = ? ORDER BY id",
            (event_id,),
        ).fetchall()
        return [
            Registration(
                r["event_id"], r["user_id"], RegistrationStatus(r["status"])
            )
            for r in rows
        ]

    def get_oldest_waitlisted(self, event_id: int) -> Registration | None:
        query = """
            SELECT event_id, user_id, status FROM registrations
            WHERE event_id = ? AND status = 'WAITLISTED'
            ORDER BY id ASC LIMIT 1
        """
        row = self.connection.execute(query, (event_id,)).fetchone()
        if row is None:
            return None
        return Registration(
            row["event_id"],
            row["user_id"],
            RegistrationStatus(row["status"]),
        )

    def promote_waitlisted(self, event_id: int, user_id: str) -> None:
        self.connection.execute(
            "UPDATE registrations SET status = 'ACTIVE' "
            "WHERE event_id = ? AND user_id = ?",
            (event_id, user_id),
        )
        self.connection.commit()
