import os, stat
from console.models import ConnectionRecord
from console.session_store import SessionStore


def _store(tmp_path):
    return SessionStore(tmp_path / "s.db")


def test_connection_crud_and_replace(tmp_path):
    s = _store(tmp_path)
    s.save_connection(ConnectionRecord("openrouter", "OpenRouter", "builtin",
                                       "https://openrouter.ai/api/v1", "sk-or-1"))
    s.save_connection(ConnectionRecord("openai", "OpenAI", "builtin",
                                       "https://api.openai.com/v1", "sk-1"))
    assert [c.provider_id for c in s.connections()] == ["openai", "openrouter"]
    s.save_connection(ConnectionRecord("openai", "OpenAI", "builtin",
                                       "https://api.openai.com/v1", "sk-2"))
    conns = {c.provider_id: c for c in s.connections()}
    assert conns["openai"].api_key == "sk-2"  # reconnect replaces
    s.close()


def test_discovered_replace_and_delete_cascades(tmp_path):
    s = _store(tmp_path)
    s.replace_discovered("openrouter", {"a/b": "https://x/v1", "c/d": "https://x/v1"})
    s.replace_discovered("openrouter", {"e/f": "https://y/v1"})
    assert s.discovered_models() == {"openrouter": {"e/f": "https://y/v1"}}
    s.save_connection(ConnectionRecord("openrouter", "OpenRouter", "builtin", "https://x/v1", "k"))
    s.delete_connection("openrouter")
    assert s.connections() == [] and s.discovered_models() == {}
    s.close()


def test_favorites_toggle_and_recent_mru_prune(tmp_path):
    s = _store(tmp_path)
    assert s.toggle_favorite("openrouter/a") is True
    assert s.toggle_favorite("openrouter/a") is False
    assert s.toggle_favorite("openrouter/b") is True
    assert s.favorites() == ["openrouter/b"]
    for i in range(25):
        s.record_pick(f"openrouter/m{i}")
    s.record_pick("openrouter/m0")  # MRU bump
    recent = s.recent_picks()
    assert recent[0] == "openrouter/m0" and len(recent) == 20
    s.close()


def test_db_file_mode_0600(tmp_path):
    db = tmp_path / "s.db"
    _store(tmp_path).close()
    assert stat.S_IMODE(os.stat(db).st_mode) == 0o600
