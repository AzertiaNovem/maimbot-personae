"""单文件 SQLite 存储：每条记录是一份 JSON，按 (kind, persona_id, sort_key) 取用。"""

from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from typing import Any, Iterator, List, Optional, Type, TypeVar

import json
import sqlite3

from .models import Persona, Record, new_id

R = TypeVar("R", bound=Record)

_SCHEMA_VERSION = 1


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        found = self._db.execute("PRAGMA user_version").fetchone()[0]
        if found > _SCHEMA_VERSION:
            raise RuntimeError(f"数据由更新版本的插件写入（{found}），请升级插件")
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS records (
                kind TEXT NOT NULL, id TEXT NOT NULL, persona_id TEXT NOT NULL,
                sort_key TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY (kind, id)
            );
            CREATE INDEX IF NOT EXISTS records_order ON records (persona_id, kind, sort_key);
            CREATE TABLE IF NOT EXISTS facts (
                persona_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY (persona_id, key)
            );
            """
        )
        self._db.execute(f"PRAGMA user_version={_SCHEMA_VERSION}")
        self.revision = 0

    def close(self) -> None:
        with self._lock:
            self._db.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """多条写入要么都成功，要么都不生效。可嵌套，以最外层为准。"""
        with self._lock:
            if self._db.in_transaction:
                yield
                return
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def put(self, record: R) -> R:
        if not record.KIND:
            raise TypeError(f"{type(record).__name__} 没有声明 KIND")
        if not record.id:
            record.id = new_id(record.KIND)
        if isinstance(record, Persona):
            record.persona_id = record.id
        if not record.persona_id:
            raise ValueError(f"{record.KIND} 缺少 persona_id")
        with self._lock:
            self._db.execute(
                "INSERT INTO records (kind, id, persona_id, sort_key, body) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT (kind, id) DO UPDATE SET sort_key = excluded.sort_key, body = excluded.body",
                (record.KIND, record.id, record.persona_id, record.sort_key(), record.model_dump_json()),
            )
            self.revision += 1
        return record

    def get(self, model: Type[R], record_id: str) -> Optional[R]:
        with self._lock:
            row = self._db.execute(
                "SELECT body FROM records WHERE kind = ? AND id = ?", (model.KIND, record_id)
            ).fetchone()
        return model.model_validate_json(row[0]) if row else None

    def need(self, model: Type[R], record_id: str) -> R:
        found = self.get(model, record_id)
        if found is None:
            raise LookupError(f"找不到这条记录：{model.KIND} {record_id}")
        return found

    def all(self, model: Type[R], persona_id: str, *, since: str = "", until: str = "", last: int = 0) -> List[R]:
        """按 sort_key 升序返回；since 含、until 不含；last 只取最后若干条。"""
        sql = "SELECT body FROM records WHERE kind = ? AND persona_id = ?"
        args: List[Any] = [model.KIND, persona_id]
        if since:
            sql += " AND sort_key >= ?"
            args.append(since)
        if until:
            sql += " AND sort_key < ?"
            args.append(until)
        sql += " ORDER BY sort_key DESC, id DESC" if last else " ORDER BY sort_key, id"
        if last:
            sql += " LIMIT ?"
            args.append(last)
        with self._lock:
            rows = self._db.execute(sql, args).fetchall()
        records = [model.model_validate_json(row[0]) for row in rows]
        return records[::-1] if last else records

    def personas(self) -> List[Persona]:
        with self._lock:
            rows = self._db.execute("SELECT body FROM records WHERE kind = 'persona' ORDER BY sort_key").fetchall()
        return [Persona.model_validate_json(row[0]) for row in rows]

    def delete(self, record: Record) -> None:
        with self._lock:
            self._db.execute("DELETE FROM records WHERE kind = ? AND id = ?", (record.KIND, record.id))
            self.revision += 1

    def delete_persona(self, persona_id: str) -> None:
        with self.transaction():
            self._db.execute("DELETE FROM records WHERE persona_id = ?", (persona_id,))
            self._db.execute("DELETE FROM facts WHERE persona_id = ?", (persona_id,))
            if self.fact("", "active_persona") == persona_id:
                self.set_fact("", "active_persona", None)
            self.revision += 1

    def fact(self, persona_id: str, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._db.execute(
                "SELECT value FROM facts WHERE persona_id = ? AND key = ?", (persona_id, key)
            ).fetchone()
        return json.loads(row[0]) if row else default

    def set_fact(self, persona_id: str, key: str, value: Any) -> None:
        with self._lock:
            if value is None:
                self._db.execute("DELETE FROM facts WHERE persona_id = ? AND key = ?", (persona_id, key))
            else:
                self._db.execute(
                    "INSERT INTO facts (persona_id, key, value) VALUES (?, ?, ?) "
                    "ON CONFLICT (persona_id, key) DO UPDATE SET value = excluded.value",
                    (persona_id, key, json.dumps(value, ensure_ascii=False)),
                )

    def active_persona(self) -> Optional[Persona]:
        active_id = self.fact("", "active_persona")
        return self.get(Persona, active_id) if active_id else None

    def activate(self, persona_id: str) -> Persona:
        persona = self.need(Persona, persona_id)
        if persona.status != "ready":
            raise ValueError("履历还没写完，不能启用")
        self.set_fact("", "active_persona", persona_id)
        self.revision += 1
        return persona
