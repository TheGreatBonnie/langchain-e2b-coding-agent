"""Durable session storage: SQLite checkpoints + session metadata."""
from __future__ import annotations

import logging
import os
import sqlite3
import time
from pathlib import Path

from console.models import ConnectionRecord
from console.permissions import PermissionRule

logger = logging.getLogger(__name__)


def state_dir() -> Path:
    override = os.environ.get("CODING_AGENT_HOME")
    if override:
        return Path(override)
    return Path.home() / ".config" / "coding-agent"


def _async_capable_saver_class():
    """SqliteSaver + the async checkpoint API the agent graph requires.

    The graph runs on Textual's asyncio loop and calls aget_tuple/aput/...;
    stock SqliteSaver raises NotImplementedError there. Its sync methods are
    thread-safe (check_same_thread=False + internal lock), so the async
    variants simply offload them to a worker thread.
    """
    import asyncio

    from langgraph.checkpoint.sqlite import SqliteSaver

    class AsyncCapableSqliteSaver(SqliteSaver):
        async def aget_tuple(self, config):
            return await asyncio.to_thread(self.get_tuple, config)

        async def alist(self, config, *, filter=None, before=None, limit=None):
            items = await asyncio.to_thread(
                lambda: list(self.list(config, filter=filter, before=before, limit=limit)))
            for item in items:
                yield item

        async def aput(self, config, checkpoint, metadata, new_versions):
            return await asyncio.to_thread(
                self.put, config, checkpoint, metadata, new_versions)

        async def aput_writes(self, config, writes, task_id, task_path=""):
            return await asyncio.to_thread(
                self.put_writes, config, writes, task_id, task_path)

        async def aget(self, config):
            return await asyncio.to_thread(self.get, config)

        async def adelete_thread(self, thread_id):
            return await asyncio.to_thread(self.delete_thread, thread_id)

    return AsyncCapableSqliteSaver


class CheckpointerHandle:
    def __init__(self, saver, cm):
        self.saver = saver
        self._cm = cm

    def close(self) -> None:
        try:
            self._cm.__exit__(None, None, None)
        except Exception:  # noqa: BLE001
            pass


def reconstruct_state(saver, thread_id: str) -> dict:
    """Rebuild full graph state from a saver's checkpoint lineage.

    LangGraph stores delta checkpoints: later checkpoints' channel_values
    omit unchanged channels (notably `messages`, which lives in per-step
    pending writes). Merge oldest→newest: channel values overwrite, then
    each checkpoint's pending writes apply (messages via the reducer).
    """
    if saver is None:
        return {}
    try:
        from langgraph.graph.message import add_messages

        cfg = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
        tuples = list(saver.list(cfg))
    except Exception:  # noqa: BLE001 - history is best-effort
        return {}
    state: dict = {}
    for tup in reversed(tuples):
        state.update(tup.checkpoint.get("channel_values") or {})
        pinned = {"configurable": {**cfg["configurable"],
                                   "checkpoint_id": tup.checkpoint.get("id")}}
        try:
            full = saver.get_tuple(pinned) or tup
        except Exception:  # noqa: BLE001
            full = tup
        for _task_id, channel, value in (full.pending_writes or []):
            if channel == "messages":
                state["messages"] = add_messages(state.get("messages") or [], value)
            elif not channel.startswith("branch:"):
                state[channel] = value
    return state


def make_checkpointer(db_path: Path) -> CheckpointerHandle | None:
    cm = None
    entered = False
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        cm = _async_capable_saver_class().from_conn_string(str(db_path))
        saver = cm.__enter__()
        entered = True
        saver.setup()
        return CheckpointerHandle(saver, cm)
    except Exception as exc:  # noqa: BLE001 - storage must never block runs
        if cm is not None and entered:
            try:
                cm.__exit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass
        logger.warning("checkpointer unavailable, running ephemeral: %s", exc)
        return None


class SessionStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self._handle = make_checkpointer(self.db_path)
        self.saver = self._handle.saver if self._handle else None
        self._conn = None
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS sessions (
                    thread_id TEXT PRIMARY KEY, title TEXT, model_alias TEXT,
                    project_name TEXT, sandbox_id TEXT,
                    created_at REAL, updated_at REAL,
                    input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0,
                    last_error TEXT)"""
            )
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS connections (
                    provider_id TEXT PRIMARY KEY, display_name TEXT, kind TEXT,
                    base_url TEXT, api_key TEXT, created_at REAL, updated_at REAL)"""
            )
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS discovered_models (
                    provider_id TEXT, model_id TEXT, base_url TEXT, fetched_at REAL,
                    PRIMARY KEY(provider_id, model_id))"""
            )
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS favorites (
                    model_ref TEXT PRIMARY KEY, created_at REAL)"""
            )
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS recent_picks (
                    model_ref TEXT PRIMARY KEY, picked_at REAL)"""
            )
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS saved_approvals (
                    project_root TEXT, action TEXT, resource TEXT, created_at REAL,
                    PRIMARY KEY(project_root, action, resource))"""
            )
            self._conn.commit()
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass
        except Exception as exc:  # noqa: BLE001 - storage must never block runs
            logger.warning("session metadata unavailable, running ephemeral: %s", exc)
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:  # noqa: BLE001
                    pass
                self._conn = None

    @property
    def available(self) -> bool:
        return self._conn is not None

    def create_or_update(self, thread_id, title=None, model_alias=None,
                         project_name=None, sandbox_id=None) -> None:
        if self._conn is None:
            return
        now = time.time()
        self._conn.execute(
            """INSERT INTO sessions (thread_id, title, model_alias, project_name,
                   sandbox_id, created_at, updated_at, input_tokens, output_tokens)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0)
               ON CONFLICT(thread_id) DO UPDATE SET
                   title = COALESCE(excluded.title, sessions.title),
                   model_alias = COALESCE(excluded.model_alias, sessions.model_alias),
                   project_name = COALESCE(excluded.project_name, sessions.project_name),
                   sandbox_id = COALESCE(excluded.sandbox_id, sessions.sandbox_id),
                   updated_at = excluded.updated_at""",
            (thread_id, title, model_alias, project_name, sandbox_id, now, now),
        )
        self._conn.commit()

    def add_tokens(self, thread_id, input_tokens: int, output_tokens: int) -> None:
        if self._conn is None:
            return
        self._conn.execute(
            """UPDATE sessions SET input_tokens = input_tokens + ?,
                   output_tokens = output_tokens + ?, updated_at = ?
               WHERE thread_id = ?""",
            (int(input_tokens), int(output_tokens), time.time(), thread_id),
        )
        self._conn.commit()

    def touch(self, thread_id, last_error=None) -> None:
        if self._conn is None:
            return
        self._conn.execute(
            """UPDATE sessions SET updated_at = ?,
                   last_error = COALESCE(?, last_error) WHERE thread_id = ?""",
            (time.time(), last_error, thread_id),
        )
        self._conn.commit()

    def load_history(self, thread_id) -> tuple[list, list]:
        """(messages, todos) reconstructed from the checkpoint lineage."""
        state = reconstruct_state(self.saver, thread_id)
        return list(state.get("messages") or []), list(state.get("todos") or [])

    def get(self, thread_id) -> dict | None:
        if self._conn is None:
            return None
        row = self._conn.execute(
            "SELECT * FROM sessions WHERE thread_id = ?", (thread_id,)).fetchone()
        return dict(row) if row else None

    def list_recent(self, limit: int = 20) -> list[dict]:
        if self._conn is None:
            return []
        rows = self._conn.execute(
            """SELECT * FROM sessions
               ORDER BY updated_at DESC, created_at DESC, thread_id DESC LIMIT ?""",
            (limit,)).fetchall()
        return [dict(r) for r in rows]

    def latest(self) -> dict | None:
        rows = self.list_recent(1)
        return rows[0] if rows else None

    # --- provider connections (/provider) ---

    def save_connection(self, record: ConnectionRecord) -> None:
        if self._conn is None:
            return
        now = time.time()
        self._conn.execute(
            """INSERT INTO connections (provider_id, display_name, kind, base_url,
                   api_key, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(provider_id) DO UPDATE SET
                   display_name = excluded.display_name, kind = excluded.kind,
                   base_url = excluded.base_url, api_key = excluded.api_key,
                   updated_at = excluded.updated_at""",
            (record.provider_id, record.display_name, record.kind,
             record.base_url.rstrip("/"), record.api_key, now, now),
        )
        self._conn.commit()

    def connections(self) -> list[ConnectionRecord]:
        if self._conn is None:
            return []
        rows = self._conn.execute(
            "SELECT * FROM connections ORDER BY display_name").fetchall()
        return [ConnectionRecord(r["provider_id"], r["display_name"], r["kind"],
                                 r["base_url"], r["api_key"]) for r in rows]

    def delete_connection(self, provider_id: str) -> None:
        if self._conn is None:
            return
        self._conn.execute(
            "DELETE FROM connections WHERE provider_id = ?", (provider_id,))
        self._conn.execute(
            "DELETE FROM discovered_models WHERE provider_id = ?", (provider_id,))
        self._conn.commit()

    def replace_discovered(self, provider_id: str, models) -> None:
        """models: Mapping[model_id, base_url]; replaces the provider's cache."""
        if self._conn is None:
            return
        now = time.time()
        self._conn.execute(
            "DELETE FROM discovered_models WHERE provider_id = ?", (provider_id,))
        self._conn.executemany(
            "INSERT INTO discovered_models (provider_id, model_id, base_url, fetched_at)"
            " VALUES (?, ?, ?, ?)",
            [(provider_id, mid, base.rstrip("/"), now) for mid, base in dict(models).items()],
        )
        self._conn.commit()

    def discovered_models(self) -> dict[str, dict[str, str]]:
        if self._conn is None:
            return {}
        rows = self._conn.execute(
            "SELECT provider_id, model_id, base_url FROM discovered_models"
            " ORDER BY provider_id, model_id").fetchall()
        out: dict[str, dict[str, str]] = {}
        for r in rows:
            out.setdefault(r["provider_id"], {})[r["model_id"]] = r["base_url"]
        return out

    def toggle_favorite(self, model_ref: str) -> bool:
        if self._conn is None:
            return False
        exists = self._conn.execute(
            "SELECT 1 FROM favorites WHERE model_ref = ?", (model_ref,)).fetchone()
        if exists:
            self._conn.execute(
                "DELETE FROM favorites WHERE model_ref = ?", (model_ref,))
            self._conn.commit()
            return False
        self._conn.execute(
            "INSERT INTO favorites (model_ref, created_at) VALUES (?, ?)",
            (model_ref, time.time()))
        self._conn.commit()
        return True

    def favorites(self) -> list[str]:
        if self._conn is None:
            return []
        rows = self._conn.execute(
            "SELECT model_ref FROM favorites ORDER BY created_at, model_ref").fetchall()
        return [r["model_ref"] for r in rows]

    def record_pick(self, model_ref: str) -> None:
        if self._conn is None:
            return
        self._conn.execute(
            """INSERT INTO recent_picks (model_ref, picked_at) VALUES (?, ?)
               ON CONFLICT(model_ref) DO UPDATE SET picked_at = excluded.picked_at""",
            (model_ref, time.time()),
        )
        self._conn.execute(
            """DELETE FROM recent_picks WHERE model_ref NOT IN
                   (SELECT model_ref FROM recent_picks ORDER BY picked_at DESC LIMIT 20)""")
        self._conn.commit()

    def recent_picks(self, limit: int = 20) -> list[str]:
        if self._conn is None:
            return []
        rows = self._conn.execute(
            "SELECT model_ref FROM recent_picks ORDER BY picked_at DESC LIMIT ?",
            (limit,)).fetchall()
        return [r["model_ref"] for r in rows]

    def save_approval(self, project_root: str, action: str, resource: str) -> None:
        if self._conn is None:
            return
        self._conn.execute(
            """INSERT INTO saved_approvals (project_root, action, resource, created_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(project_root, action, resource)
               DO UPDATE SET created_at = excluded.created_at""",
            (str(project_root), action, resource, time.time()),
        )
        self._conn.commit()

    def saved_approvals(self, project_root: str) -> list[PermissionRule]:
        if self._conn is None:
            return []
        rows = self._conn.execute(
            "SELECT action, resource FROM saved_approvals WHERE project_root = ?"
            " ORDER BY created_at, action, resource",
            (str(project_root),)).fetchall()
        return [PermissionRule(r["action"], r["resource"], "allow", source="saved")
                for r in rows]

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:  # noqa: BLE001
                pass
            self._conn = None
        if self._handle:
            self._handle.close()
