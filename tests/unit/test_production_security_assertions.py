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
        mcp_server_auth_required=True,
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