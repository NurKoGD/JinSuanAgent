def test_explicit_existing_env_is_read_without_copying(tmp_path, monkeypatch):
    from jinsuan.config import Settings

    previous = tmp_path / "previous.env"
    previous.write_text("DEEPSEEK_API_KEY=test-only-key\nDEEPSEEK_MODEL=example-model\n", encoding="utf-8")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
    settings = Settings.load(tmp_path, credential_file=previous)
    assert settings.api_key.get_secret_value() == "test-only-key"
    assert not (tmp_path / ".env").exists()
    assert "test-only-key" not in repr(settings)


def test_environment_wins_over_legacy_file(tmp_path, monkeypatch):
    from jinsuan.config import Settings

    previous = tmp_path / "previous.env"
    previous.write_text("DEEPSEEK_API_KEY=older-key\n", encoding="utf-8")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "environment-key")
    settings = Settings.load(tmp_path, credential_file=previous)
    assert settings.api_key.get_secret_value() == "environment-key"


def test_current_default_model_is_used_when_not_configured(tmp_path, monkeypatch):
    from jinsuan.config import Settings

    (tmp_path / ".env").write_text("DEEPSEEK_API_KEY=test-key\n", encoding="utf-8")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)

    settings = Settings.load(tmp_path)

    assert settings.model == "deepseek-flash"
