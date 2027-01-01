"""Regression tests for per-user SHIBL memory, settings and Waker ownership."""
import user_store


def _fresh_db(monkeypatch, tmp_path):
    monkeypatch.setattr(user_store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(user_store, "DB_PATH", tmp_path / "test.sqlite3")


def test_memory_and_settings_are_user_scoped(monkeypatch, tmp_path):
    _fresh_db(monkeypatch, tmp_path)
    first = user_store.register("alpha_user", "StrongPass123!")
    second = user_store.register("beta_user", "StrongPass456!")
    user_store.memory_set(first["id"], "watchlist", ["EURUSD"])
    user_store.setting_set(first["id"], "market", "OTC")
    assert user_store.memory_get(first["id"])["watchlist"] == ["EURUSD"]
    assert user_store.memory_get(second["id"]) == {}
    assert user_store.setting_get(first["id"], "market") == "OTC"
    assert user_store.setting_get(second["id"], "market") is None


def test_signal_and_learning_are_owned_by_creating_user(monkeypatch, tmp_path):
    _fresh_db(monkeypatch, tmp_path)
    first = user_store.register("owner_one", "StrongPass123!")
    second = user_store.register("owner_two", "StrongPass456!")
    signal = {"checks": [{"key": "momentum", "passed": True}], "score": 71}
    signal_id = user_store.save_signal(first["id"], "EURUSD", "STANDARD", 60, signal, 123456.0)
    assert user_store.get_signal(second["id"], signal_id) is None
    assert user_store.close_signal(second["id"], signal_id, "win") is None
    result = user_store.close_signal(first["id"], signal_id, "win")
    assert result["learning_samples"] == 1
    assert len(user_store.learning_records(first["id"])) == 1
    assert user_store.learning_records(second["id"]) == []
