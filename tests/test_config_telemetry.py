import config
import telemetry


def test_secret_falls_back_to_env_var(monkeypatch):
    monkeypatch.delenv("KEY_VAULT_URL", raising=False)
    monkeypatch.setenv("SEARCH_API_KEY", "local-test-value")
    assert config.get_secret("search-api-key") == "local-test-value"


def test_secret_default_when_unset(monkeypatch):
    monkeypatch.delenv("KEY_VAULT_URL", raising=False)
    monkeypatch.delenv("MISSING_SECRET", raising=False)
    assert config.get_secret("missing-secret", default="fallback") == "fallback"
    assert config.get_secret("missing-secret") is None


def test_settings_defaults(monkeypatch):
    for var in ("STORAGE_ACCOUNT_NAME", "INCOMING_CONTAINER",
                "PROCESSED_CONTAINER", "PROCESS_QUEUE", "KEY_VAULT_URL",
                "SEARCH_ENDPOINT"):
        monkeypatch.delenv(var, raising=False)
    settings = config.Settings.from_env()
    assert settings.incoming_container == "incoming"
    assert settings.processed_container == "processed"
    assert settings.process_queue == "process-document"
    assert settings.key_vault_url is None


def test_telemetry_correlation_id_stable_within_scope():
    cid = telemetry.new_correlation_id()
    assert telemetry.get_correlation_id() == cid
    payload = telemetry.log_event(
        "DocumentProcessed",
        properties={"category": "invoice"},
        metrics={"confidence": 0.9},
    )
    assert payload["correlationId"] == cid
    assert payload["properties"] == {"category": "invoice"}
    assert payload["metrics"] == {"confidence": 0.9}


def test_telemetry_new_scope_changes_id():
    first = telemetry.new_correlation_id()
    second = telemetry.new_correlation_id()
    assert first != second
