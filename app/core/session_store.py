from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import aiosqlite

from .settings import settings


@dataclass
class Session:
    session_id: str
    call_uuid: str | None
    client_name: str
    phone_number: str
    customer_name: str
    status: str
    current_step: int
    transcript: List[Dict[str, Any]]
    interest_score: int
    no_input_count: int
    last_question_id: str
    last_prompt: str
    summary: str
    created_at: str
    updated_at: str


class SessionStore:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path

    async def init(self) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    call_uuid TEXT,
                    client_name TEXT NOT NULL,
                    phone_number TEXT NOT NULL,
                    customer_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    current_step INTEGER NOT NULL,
                    transcript TEXT NOT NULL,
                    interest_score INTEGER NOT NULL,
                    no_input_count INTEGER NOT NULL,
                    last_question_id TEXT NOT NULL,
                    last_prompt TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            cursor = await db.execute("PRAGMA table_info(sessions)")
            columns = await cursor.fetchall()
            await cursor.close()
            existing = {col[1] for col in columns}
            migrations = {
                "summary": "ALTER TABLE sessions ADD COLUMN summary TEXT NOT NULL DEFAULT ''",
                "last_question_id": "ALTER TABLE sessions ADD COLUMN last_question_id TEXT NOT NULL DEFAULT ''",
                "last_prompt": "ALTER TABLE sessions ADD COLUMN last_prompt TEXT NOT NULL DEFAULT ''",
            }
            for name, stmt in migrations.items():
                if name not in existing:
                    await db.execute(stmt)
            await db.commit()

    async def create_session(
        self,
        session_id: str,
        client_name: str,
        phone_number: str,
        customer_name: str,
    ) -> Session:
        now = datetime.now(timezone.utc).isoformat()
        transcript: List[Dict[str, Any]] = []
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO sessions (
                    session_id, call_uuid, client_name, phone_number, customer_name,
                    status, current_step, transcript, interest_score, no_input_count,
                    last_question_id, last_prompt, summary, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    None,
                    client_name,
                    phone_number,
                    customer_name,
                    "initiated",
                    0,
                    json.dumps(transcript),
                    50,
                    0,
                    "",
                    "",
                    "",
                    now,
                    now,
                ),
            )
            await db.commit()
        return await self.get_by_session_id(session_id)

    async def get_by_session_id(self, session_id: str) -> Session:
        row = await self._fetchone(
            """
            SELECT session_id, call_uuid, client_name, phone_number, customer_name,
                   status, current_step, transcript, interest_score, no_input_count,
                   last_question_id, last_prompt, summary, created_at, updated_at
            FROM sessions WHERE session_id = ?
            """,
            (session_id,),
        )
        if not row:
            raise KeyError(f"Session not found: {session_id}")
        return self._row_to_session(row)

    async def get_by_call_uuid(self, call_uuid: str) -> Optional[Session]:
        row = await self._fetchone(
            """
            SELECT session_id, call_uuid, client_name, phone_number, customer_name,
                   status, current_step, transcript, interest_score, no_input_count,
                   last_question_id, last_prompt, summary, created_at, updated_at
            FROM sessions WHERE call_uuid = ?
            """,
            (call_uuid,),
        )
        if not row:
            return None
        return self._row_to_session(row)

    async def attach_call_uuid(self, session_id: str, call_uuid: str) -> None:
        await self._update_fields(session_id, {"call_uuid": call_uuid, "status": "in_progress"})

    async def advance_step(self, session_id: str, next_step: int) -> None:
        await self._update_fields(session_id, {"current_step": next_step})

    async def increment_no_input(self, session_id: str) -> int:
        session = await self.get_by_session_id(session_id)
        new_count = session.no_input_count + 1
        await self._update_fields(session_id, {"no_input_count": new_count})
        return new_count

    async def reset_no_input(self, session_id: str) -> None:
        await self._update_fields(session_id, {"no_input_count": 0})

    async def append_turn(self, session_id: str, turn: Dict[str, Any]) -> None:
        session = await self.get_by_session_id(session_id)
        transcript = session.transcript
        transcript.append(turn)
        await self._update_fields(session_id, {"transcript": json.dumps(transcript)})

    async def adjust_interest(self, session_id: str, delta: int) -> None:
        session = await self.get_by_session_id(session_id)
        score = max(0, min(100, session.interest_score + delta))
        await self._update_fields(session_id, {"interest_score": score})

    async def set_status(self, session_id: str, status: str) -> None:
        await self._update_fields(session_id, {"status": status})

    async def set_summary(self, session_id: str, summary: str) -> None:
        await self._update_fields(session_id, {"summary": summary})

    async def set_last_prompt(self, session_id: str, question_id: str, prompt: str) -> None:
        await self._update_fields(
            session_id,
            {"last_question_id": question_id, "last_prompt": prompt},
        )

    async def _update_fields(self, session_id: str, fields: Dict[str, Any]) -> None:
        if not fields:
            return
        now = datetime.now(timezone.utc).isoformat()
        fields["updated_at"] = now
        columns = ", ".join(f"{key} = ?" for key in fields)
        values = list(fields.values()) + [session_id]
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                f"UPDATE sessions SET {columns} WHERE session_id = ?",
                values,
            )
            await db.commit()

    def _row_to_session(self, row: aiosqlite.Row | tuple) -> Session:
        (
            session_id,
            call_uuid,
            client_name,
            phone_number,
            customer_name,
            status,
            current_step,
            transcript,
            interest_score,
            no_input_count,
            last_question_id,
            last_prompt,
            summary,
            created_at,
            updated_at,
        ) = row
        transcript_list = json.loads(transcript) if transcript else []
        return Session(
            session_id=session_id,
            call_uuid=call_uuid,
            client_name=client_name,
            phone_number=phone_number,
            customer_name=customer_name,
            status=status,
            current_step=current_step,
            transcript=transcript_list,
            interest_score=interest_score,
            no_input_count=no_input_count,
            last_question_id=last_question_id,
            last_prompt=last_prompt,
            summary=summary,
            created_at=created_at,
            updated_at=updated_at,
        )

    async def _fetchone(self, query: str, params: tuple) -> tuple | None:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(query, params)
            row = await cursor.fetchone()
            await cursor.close()
            return row


def get_session_store() -> SessionStore:
    db_path = settings.data_path / "sessions.db"
    settings.data_path.mkdir(parents=True, exist_ok=True)
    return SessionStore(str(db_path))
