from console.session_store import SessionStore, state_dir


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
