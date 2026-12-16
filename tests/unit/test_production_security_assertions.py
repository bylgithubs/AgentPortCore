from __future__ import annotations

import types

import pytest


def _prod_settings(**kw):
    base = dict(
        app_env="prod",
        jwt_secret="a-very-long-random-production-secret-not-the-default",
        secret_master_key="x" * 32,
        secret_manager_impl="local",
        dev_skip_mfa=False,
        dev_fixed_token=False,
        dev_fail_open=False,
        mcp_server_auth_required=True,
        permission_adapter_impl="authz_service",
        authz_service_abac_mode="enforce",
        cors_origins="https://console.example.com",
    )
    base.update(kw)
    return types.SimpleNamespace(**base)


def test_prod_allows_mcp_auth_enabled():
    from agentportcore.engine.server.main import _assert_production_security

    _assert_production_security(_prod_settings(mcp_server_auth_required=True))


def test_prod_rejects_mcp_auth_disabled():
    from agentportcore.engine.server.main import _assert_production_security

    with pytest.raises(SystemExit):
        _assert_production_security(_prod_settings(mcp_server_auth_required=False))


def test_non_prod_skips_mcp_assertion():
    from agentportcore.engine.server.main import _assert_production_security

    _assert_production_security(_prod_settings(app_env="dev", mcp_server_auth_required=False))


def test_prod_rejects_dev_fail_open():
    from agentportcore.engine.server.main import _assert_production_security

    with pytest.raises(SystemExit):
        _assert_production_security(_prod_settings(dev_fail_open=True))


def test_prod_rejects_non_authz_adapter():
    from agentportcore.engine.server.main import _assert_production_security

    with pytest.raises(SystemExit):
        _assert_production_security(_prod_settings(permission_adapter_impl="postgres"))


def test_non_prod_allows_dev_fail_open():
    from agentportcore.engine.server.main import _assert_production_security

    _assert_production_security(
        _prod_settings(app_env="dev", dev_fail_open=True, permission_adapter_impl="postgres")
    )


def test_prod_rejects_dev_authz_deny_pg_recheck():
    from agentportcore.engine.server.main import _assert_production_security

    with pytest.raises(SystemExit):
        _assert_production_security(_prod_settings(dev_authz_deny_pg_recheck=True))


def test_non_prod_allows_dev_authz_deny_pg_recheck():
    from agentportcore.engine.server.main import _assert_production_security

    _assert_production_security(_prod_settings(app_env="dev", dev_authz_deny_pg_recheck=True))


def test_dev_skip_production_assertions_silences_non_prod():
    from agentportcore.engine.server.main import _assert_production_security

    _assert_production_security(
        _prod_settings(
            app_env="dev",
            dev_skip_production_assertions=True,
            mcp_server_auth_required=False,
            dev_fail_open=True,
        )
    )


def test_prod_ignores_dev_skip_assertions_switch():
    from agentportcore.engine.server.main import _assert_production_security

    with pytest.raises(SystemExit):
        _assert_production_security(
            _prod_settings(
                dev_skip_production_assertions=True,
                mcp_server_auth_required=False,
            )
        )


def test_collect_security_findings_returns_fatal_and_warnings():
    from agentportcore.engine.server.main import _collect_security_findings

    fatal, warnings = _collect_security_findings(
        _prod_settings(
            permission_adapter_impl="postgres",
            authz_service_abac_mode="off",
            cors_origins="*",
        )
    )
    assert any("permission_adapter_impl" in f for f in fatal)
    assert any("abac_mode" in f for f in fatal)
    assert any("cors" in w for w in warnings)