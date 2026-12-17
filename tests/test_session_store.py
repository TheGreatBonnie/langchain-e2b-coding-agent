import pytest

from console.session_store import SessionStore, make_checkpointer, state_dir


def test_state_dir_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("CODING_AGENT_HOME", str(tmp_path))
    assert state_dir() == tmp_path


def test_store_crud_and_latest(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    store.create_or_update("t1", title="first task", model_alias="deepseek-pro",
                           project_name="calc", sandbox_id="sb-1")
    store.create_or_update("t2", title="second")
    row = store.get("t1")
    assert row["title"] == "first task" and row["sandbox_id"] == "sb-1"
    assert store.latest()["thread_id"] == "t2"  # most recently touched
    store.add_tokens("t1", 100, 40)
    store.add_tokens("t1", 5, 5)
    row = store.get("t1")
    assert (row["input_tokens"], row["output_tokens"]) == (105, 45)
    assert [r["thread_id"] for r in store.list_recent()] == ["t1", "t2"]
    store.close()


def test_saver_roundtrip_thread_isolation(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    assert store.saver is not None
    # LangGraph checkpoint round-trip via put/get with minimal config
    from langgraph.checkpoint.base import Checkpoint, CheckpointMetadata
    cfg = {"configurable": {"thread_id": "t1", "checkpoint_ns": "", "checkpoint_id": "1"}}
    ckpt = Checkpoint(v=1, id="1", ts="2026-12-17T00:00:00Z", channel_values={},
                      channel_versions={}, versions_seen={}, updated_channels=[])
    meta = CheckpointMetadata(source="loop", step=0, writes={}, parents={})
    store.saver.put(cfg, ckpt, meta, {})
    got = store.saver.get_tuple({**cfg, "configurable": {"thread_id": "t1", "checkpoint_ns": ""}})
    assert got is not None and got.checkpoint["id"] == "1"
    other = store.saver.get_tuple({**cfg, "configurable": {"thread_id": "t2", "checkpoint_ns": ""}})
    assert other is None
    store.close()


def _bad_db_path(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory")
    return blocker / "s.db"


def test_make_checkpointer_bad_path_returns_none(tmp_path):
    assert make_checkpointer(_bad_db_path(tmp_path)) is None


def test_session_store_bad_path_degrades(tmp_path):
    store = SessionStore(_bad_db_path(tmp_path))
    assert store.saver is None
    assert store.available is False
    assert store.get("t1") is None
    assert store.list_recent() == []
    assert store.latest() is None
    store.create_or_update("t1", title="x")
    store.add_tokens("t1", 1, 1)
    store.touch("t1", last_error="boom")
    assert store.get("t1") is None
    store.close()


def test_list_recent_tie_breaker(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    store.create_or_update("ta", title="a")
    store.create_or_update("tb", title="b")
    # Force identical timestamps so ordering must fall back to thread_id DESC.
    store._conn.execute(
        "UPDATE sessions SET created_at = 1000.0, updated_at = 1000.0")
    store._conn.commit()
    assert [r["thread_id"] for r in store.list_recent()] == ["tb", "ta"]
    store.close()


@pytest.mark.asyncio
async def test_saver_supports_async_checkpoint_methods(tmp_path):
    """The agent graph runs on Textual's asyncio loop and calls the saver's
    async methods (Sync SqliteSaver raises NotImplementedError there)."""
    from langgraph.checkpoint.base import Checkpoint, CheckpointMetadata

    store = SessionStore(tmp_path / "s.db")
    saver = store.saver
    cfg = {"configurable": {"thread_id": "t1", "checkpoint_ns": ""}}
    ckpt = Checkpoint(v=1, id="1", ts="2026-12-17T00:00:00Z", channel_values={},
                      channel_versions={}, versions_seen={}, updated_channels=[])
    meta = CheckpointMetadata(source="loop", step=0, writes={}, parents={})
    out_cfg = await saver.aput(cfg, ckpt, meta, {})
    got = await saver.aget_tuple(out_cfg)
    assert got is not None and got.checkpoint["id"] == "1"
    listed = [t async for t in saver.alist(cfg)]
    assert len(listed) == 1
    await saver.aput_writes(out_cfg, [("ch", "val")], task_id="task-1")
    store.close()


def test_load_history_reconstructs_delta_writes(tmp_path):
    """Real LangGraph checkpoints store messages as pending writes, not in
    channel_values; load_history must merge channel values + writes across
    the checkpoint lineage (oldest to newest)."""
    from langchain_core.messages import HumanMessage
    from langgraph.checkpoint.base import Checkpoint, CheckpointMetadata

    store = SessionStore(tmp_path / "s.db")
    cfg = {"configurable": {"thread_id": "t1", "checkpoint_ns": "", "checkpoint_id": "1"}}
    ckpt = Checkpoint(v=1, id="1", ts="2026-12-17T00:00:00Z", channel_values={},
                      channel_versions={}, versions_seen={}, updated_channels=[])
    meta = CheckpointMetadata(source="loop", step=0, writes={}, parents={})
    store.saver.put(cfg, ckpt, meta, {})
    store.saver.put_writes(cfg, [("messages", [HumanMessage(content="hi there", id="h1")])],
                           task_id="task-1")
    messages, _todos = store.load_history("t1")
    assert [getattr(m, "content", "") for m in messages] == ["hi there"]
    store.close()
