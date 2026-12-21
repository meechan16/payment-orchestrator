"""Startup safety: settings checks, schema version checks and the demo merchant's public key."""
import pytest

from app import config, db


def test_safe_defaults_pass():
    assert config.problems() == []


def test_lease_shorter_than_timeout_is_refused(monkeypatch):
    monkeypatch.setattr(config, "JOB_LEASE", config.PROVIDER_TIMEOUT)
    with pytest.raises(config.ConfigError, match="JOB_LEASE"):
        config.validate()


def test_production_refuses_placeholder_secrets(monkeypatch):
    monkeypatch.setattr(config, "APP_ENV", "production")
    monkeypatch.setattr(config, "DATABASE_URL", "postgresql://pay:pay@db:5432/pay")
    monkeypatch.setattr(config, "DEMO_MODE", True)
    found = config.problems()
    assert any("DATABASE_URL" in p for p in found)
    assert any("DEMO_MODE" in p for p in found)

    monkeypatch.setattr(config, "DATABASE_URL", "postgresql://pay:s3cret-from-a-vault@db:5432/pay")
    monkeypatch.setattr(config, "DEMO_API_KEY", "sk_live_demo_7f3a")
    monkeypatch.setattr(config, "DEMO_WEBHOOK_SECRET", "whsec_9b2c")
    assert config.problems() == ["ALLOW_PRIVATE_WEBHOOKS would let merchants point webhooks at internal services"]
    monkeypatch.setattr(config, "ALLOW_PRIVATE_WEBHOOKS", False)
    assert config.problems() == []
    monkeypatch.setattr(config, "ADMIN_TOKEN", "short")
    assert config.problems() == ["ADMIN_TOKEN must be at least 32 characters"]


def test_stripe_needs_a_test_mode_key(monkeypatch):
    monkeypatch.setattr(config, "PROVIDERS", {"stripe": ""})
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "")
    assert any("STRIPE_SECRET_KEY is not set" in p for p in config.problems())
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "sk_live_abc")
    assert any("test-mode key" in p for p in config.problems())
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "sk_test_abc")
    assert config.problems() == []


def test_unknown_app_env_is_refused(monkeypatch):
    monkeypatch.setattr(config, "APP_ENV", "prod")
    assert any("APP_ENV" in p for p in config.problems())


def test_disabled_merchant_key_stops_working(client, pay):
    assert pay().status_code == 202
    db.disable_merchant("m1")
    r = pay()
    assert r.status_code == 401
    client.headers["Authorization"] = "Bearer key2"
    assert pay().status_code == 202  # other merchants are untouched


def test_schema_check_catches_an_unmigrated_database(client):
    db.check_schema()
    with db.tx() as c:
        head = c.execute("SELECT version_num FROM alembic_version").fetchone()["version_num"]
        c.execute("UPDATE alembic_version SET version_num='0001'")
    try:
        with pytest.raises(RuntimeError, match=r"python -m app\.migrate"):
            db.check_schema()
    finally:
        with db.tx() as c:
            c.execute("UPDATE alembic_version SET version_num=%s", (head,))


def test_dashboard_answers_head():
    """Hosts and uptime checkers probe the demo page with HEAD; it should not be a 405."""
    from app import demo
    route = next(r for r in demo.router.routes if getattr(r, "path", None) == "/")
    assert {"GET", "HEAD"} <= route.methods  # type: ignore[attr-defined]
