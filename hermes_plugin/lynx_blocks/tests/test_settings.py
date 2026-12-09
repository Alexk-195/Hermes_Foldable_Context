# @file_purpose Tests for lynx_blocks settings precedence, YAML loading, validation, file reload, and database path independence
# @keywords test_settings SettingsLoader load_settings DEFAULTS LYNX_BLOCKS_CONFIG precedence mtime invalid unknown ops sum
import logging
import os
from pathlib import Path

import pytest

import settings
from context_ops_tool import EngineConfig
from settings import DEFAULTS, SettingsLoader

ENV_NAMES = (
    "LYNX_BLOCKS_DB", "LYNX_BLOCKS_CLEANUP_FRACTION", "LYNX_BLOCKS_EMERGENCY_FRACTION",
    "LYNX_BLOCKS_EMERGENCY_TARGET", "LYNX_BLOCKS_PROTECT_USERS", "LYNX_BLOCKS_PROTECT_PAIRS",
    "LYNX_BLOCKS_CHARS_PER_TOKEN", "LYNX_BLOCKS_SUM_MODEL", "LYNX_BLOCKS_SUM_PROVIDER",
    "LYNX_BLOCKS_SUM_TIMEOUT", "LYNX_BLOCKS_SUM_MAX_TOKENS", "LYNX_BLOCKS_SUM_STUB",
)


def clear_settings_env(monkeypatch):
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


def test_autouse_fixture_points_at_a_missing_config_file(lynx_blocks_db):
    config_path = Path(os.environ["LYNX_BLOCKS_CONFIG"])
    assert config_path.name == "lynx_blocks_config.yaml"
    assert not config_path.exists()


def test_example_file_documents_every_setting_and_loads(tmp_path, monkeypatch):
    pytest.importorskip("yaml")
    clear_settings_env(monkeypatch)
    example = Path(__file__).parents[1] / "config.example.yaml"
    monkeypatch.setenv("LYNX_BLOCKS_CONFIG", str(example))

    config = EngineConfig.from_env()

    assert config.db == str(Path(DEFAULTS["db"]).expanduser())
    assert (config.cleanup_fraction, config.emergency_fraction, config.emergency_target) == (0.50, 0.90, 0.50)
    assert (config.keep_users, config.keep_pairs, config.chars_per_token) == (2, 3, 4)
    assert (config.sum_model, config.sum_provider, config.sum_timeout, config.sum_max_tokens, config.sum_stub) == (
        "", "", 120.0, 8000, False)
    assert config.limits.max_ops == 50
    assert config.limits.max_ids == 200
    assert config.limits.target_text == 500
    assert config.limits.max_text == 1500


def test_every_environment_setting_overrides_the_file(tmp_path, monkeypatch):
    pytest.importorskip("yaml")
    clear_settings_env(monkeypatch)
    config_path = tmp_path / "config.yaml"
    file_db = tmp_path / "file.db"
    env_db = tmp_path / "env.db"
    config_path.write_text(
        f"""db: {file_db}
cleanup_fraction: 0.1
emergency_fraction: 0.2
emergency_target: 0.3
protect_users: 1
protect_pairs: 2
chars_per_token: 3
sum:
  model: file-model
  provider: file-provider
  timeout: 30
  max_tokens: 400
  stub: false
ops:
  max_ops: 7
  max_ids: 8
  target_text: 90
  max_text: 600
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("LYNX_BLOCKS_CONFIG", str(config_path))
    file_config = EngineConfig.from_env()
    assert file_config.db == str(file_db)
    assert (file_config.cleanup_fraction, file_config.emergency_fraction, file_config.emergency_target) == (0.1, 0.2, 0.3)
    assert (file_config.keep_users, file_config.keep_pairs, file_config.chars_per_token) == (1, 2, 3)
    assert (file_config.sum_model, file_config.sum_provider, file_config.sum_timeout, file_config.sum_max_tokens,
            file_config.sum_stub) == ("file-model", "file-provider", 30.0, 400, False)
    assert (file_config.limits.max_ops, file_config.limits.max_ids, file_config.limits.target_text,
            file_config.limits.max_text) == (7, 8, 90, 600)
    overrides = {
        "LYNX_BLOCKS_DB": str(env_db),
        "LYNX_BLOCKS_CLEANUP_FRACTION": "0.6",
        "LYNX_BLOCKS_EMERGENCY_FRACTION": "0.7",
        "LYNX_BLOCKS_EMERGENCY_TARGET": "0.4",
        "LYNX_BLOCKS_PROTECT_USERS": "4",
        "LYNX_BLOCKS_PROTECT_PAIRS": "5",
        "LYNX_BLOCKS_CHARS_PER_TOKEN": "6",
        "LYNX_BLOCKS_SUM_MODEL": "env-model",
        "LYNX_BLOCKS_SUM_PROVIDER": "env-provider",
        "LYNX_BLOCKS_SUM_TIMEOUT": "45",
        "LYNX_BLOCKS_SUM_MAX_TOKENS": "900",
        "LYNX_BLOCKS_SUM_STUB": "true",
    }
    for name, value in overrides.items():
        monkeypatch.setenv(name, value)

    config = EngineConfig.from_env()

    assert config.db == str(env_db)
    assert (config.cleanup_fraction, config.emergency_fraction, config.emergency_target) == (0.6, 0.7, 0.4)
    assert (config.keep_users, config.keep_pairs, config.chars_per_token) == (4, 5, 6)
    assert (config.sum_model, config.sum_provider, config.sum_timeout, config.sum_max_tokens, config.sum_stub) == (
        "env-model", "env-provider", 45.0, 900, True)
    assert (config.limits.max_ops, config.limits.max_ids, config.limits.target_text, config.limits.max_text) == (
        7, 8, 90, 600)


def test_file_values_unknown_keys_and_invalid_values(caplog, tmp_path, monkeypatch):
    pytest.importorskip("yaml")
    clear_settings_env(monkeypatch)
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        """cleanup_fraction: 1.5
unrecognized: true
sum:
  stub: maybe
ops:
  max_ops: 0
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("LYNX_BLOCKS_CONFIG", str(config_path))
    caplog.set_level(logging.WARNING, logger="lynx_blocks.settings")

    config = EngineConfig.from_env()

    assert config.cleanup_fraction == DEFAULTS["cleanup_fraction"]
    assert config.sum_stub is DEFAULTS["sum"]["stub"]
    assert config.limits.max_ops == DEFAULTS["ops"]["max_ops"]
    assert "unknown lynx_blocks config key unrecognized" in caplog.text
    assert "invalid file value for cleanup_fraction" in caplog.text
    assert "invalid file value for sum.stub" in caplog.text
    assert "invalid file value for ops.max_ops" in caplog.text


def test_missing_and_broken_files_fall_back_without_raising(tmp_path, monkeypatch, caplog):
    pytest.importorskip("yaml")
    clear_settings_env(monkeypatch)
    config_path = tmp_path / "missing.yaml"
    monkeypatch.setenv("LYNX_BLOCKS_CONFIG", str(config_path))
    loader = SettingsLoader()
    assert loader.load()["cleanup_fraction"] == DEFAULTS["cleanup_fraction"]

    config_path.write_text("ops: [not a mapping\n", encoding="utf-8")
    caplog.set_level(logging.WARNING, logger="lynx_blocks.settings")
    assert loader.load()["cleanup_fraction"] == DEFAULTS["cleanup_fraction"]
    assert "Could not read lynx_blocks config" in caplog.text


def test_changed_file_mtime_reloads_settings(tmp_path, monkeypatch):
    pytest.importorskip("yaml")
    clear_settings_env(monkeypatch)
    config_path = tmp_path / "config.yaml"
    config_path.write_text("cleanup_fraction: 0.4\n", encoding="utf-8")
    monkeypatch.setenv("LYNX_BLOCKS_CONFIG", str(config_path))
    loader = SettingsLoader()
    assert loader.load()["cleanup_fraction"] == 0.4
    before = config_path.stat()

    config_path.write_text("cleanup_fraction: 0.55\n", encoding="utf-8")
    os.utime(config_path, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))

    assert loader.load()["cleanup_fraction"] == 0.55


def test_config_file_location_is_independent_of_database_override(tmp_path, monkeypatch):
    pytest.importorskip("yaml")
    clear_settings_env(monkeypatch)
    config_path = tmp_path / "elsewhere.yaml"
    configured_db = tmp_path / "configured.db"
    env_db = tmp_path / "override.db"
    config_path.write_text(f"db: {configured_db}\n", encoding="utf-8")
    monkeypatch.setenv("LYNX_BLOCKS_CONFIG", str(config_path))
    monkeypatch.setenv("LYNX_BLOCKS_DB", str(env_db))

    values = SettingsLoader().load()

    assert values["db"] == str(env_db)
    assert Path(os.environ["LYNX_BLOCKS_CONFIG"]) == config_path
    assert config_path.exists()


def test_running_engine_reloads_file_before_selection_and_context_ops(tmp_path, monkeypatch):
    pytest.importorskip("yaml")
    pytest.importorskip("agent.context_engine")
    from engine import LynxBlocksEngine
    from tree_store import Store

    clear_settings_env(monkeypatch)
    config_path = tmp_path / "config.yaml"
    first_root, second_root = tmp_path / "first", tmp_path / "second"
    first_root.mkdir()
    second_root.mkdir()
    first_db, second_db = first_root / "lynx_blocks.db", second_root / "lynx_blocks.db"
    config_path.write_text(
        f"db: {first_db}\nemergency_fraction: 0.8\nops:\n  max_ops: 1\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("LYNX_BLOCKS_CONFIG", str(config_path))
    engine = LynxBlocksEngine(config=EngineConfig.from_env(), is_real_user_message=lambda msg: True)
    engine.bind_session_state(session_id="settings-reload")
    engine.update_model("test/model", 1000)
    engine.store().register_leaf("settings-reload", "user", "first tree", "first-uid", turn=1)
    second_store = Store(second_db)
    second_store.register_leaf("settings-reload", "user", "second tree", "second-uid", turn=1)
    second_store.close()
    assert "first tree" in engine._rendered("settings-reload")[0].text
    assert engine.store().db_path == first_db
    assert engine.threshold_tokens == 800

    before = config_path.stat()
    config_path.write_text(
        f"db: {second_db}\nemergency_fraction: 0.6\nops:\n  max_ops: 2\n",
        encoding="utf-8",
    )
    os.utime(config_path, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))
    engine.select_context([], conversation_messages=[])
    assert engine.config.emergency_fraction == 0.6
    assert engine.threshold_tokens == 600
    assert engine.store().db_path == second_db
    assert "second tree" in engine._rendered("settings-reload")[0].text

    result = engine.handle_tool_call("context_ops", {"ops": "BOGUS\nBOGUS"}, messages=[])
    assert "line 2: unknown op BOGUS" in result

    before = config_path.stat()
    config_path.write_text(
        f"db: {second_db}\nemergency_fraction: 0.6\nops:\n  max_ops: 1\n",
        encoding="utf-8",
    )
    os.utime(config_path, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))
    result = engine.handle_tool_call("context_ops", {"ops": "BOGUS\nBOGUS"}, messages=[])
    assert "line 2: too many ops, limit 1" in result
    engine.close()


def test_settings_file_without_pyyaml_uses_defaults_and_environment(tmp_path, monkeypatch, caplog):
    clear_settings_env(monkeypatch)
    config_path = tmp_path / "config.yaml"
    config_path.write_text("cleanup_fraction: 0.4\n", encoding="utf-8")
    monkeypatch.setenv("LYNX_BLOCKS_CONFIG", str(config_path))
    monkeypatch.setenv("LYNX_BLOCKS_PROTECT_USERS", "7")

    def fail_import():
        raise ImportError("No module named 'yaml'")

    monkeypatch.setattr(settings, "_load_yaml", fail_import)
    caplog.set_level(logging.ERROR, logger="lynx_blocks.settings")

    values = SettingsLoader().load()

    assert values["cleanup_fraction"] == DEFAULTS["cleanup_fraction"]  # file value 0.4 ignored
    assert values["protect_users"] == 7  # environment still applies
    assert "needs PyYAML" in caplog.text
    assert str(config_path) in caplog.text
