"""多租户 Schema 物理隔离启动验证测试。

验证:
  1. single-tenant 模式不校验 schema 列表
  2. multi-tenant 模式 schema 列表必须 >= 2 且无重复
  3. multi-tenant 必须包含 core schema "agentportcore"
  4. main._assert_schema_isolation 对非法配置 raise AssertionError

硬边界: 只走 config.settings + server.main._assert_schema_isolation
"""

from __future__ import annotations

import pytest
from agentportcore.engine.config.settings import Settings
from agentportcore.engine.server.main import _assert_schema_isolation


class TestSchemaIsolationSingleTenant:
    def test_single_tenant_skips_schema_check(self) -> None:
        s = Settings(tenant_mode="single", schema_isolation_enabled=True)
        _assert_schema_isolation(s)

    def test_single_tenant_with_empty_product_schemas_ok(self) -> None:
        s = Settings(tenant_mode="single", product_schemas=[], schema_isolation_enabled=True)
        _assert_schema_isolation(s)


class TestSchemaIsolationMultiTenant:
    def test_multi_tenant_valid_schemas_pass(self) -> None:
        s = Settings(
            tenant_mode="multi",
            product_schemas=["agentportcore", "product_a", "product_b"],
            schema_isolation_enabled=True,
        )
        _assert_schema_isolation(s)

    def test_multi_tenant_requires_at_least_two_schemas(self) -> None:
        s = Settings(
            tenant_mode="multi",
            product_schemas=["agentportcore"],
            schema_isolation_enabled=True,
        )
        with pytest.raises(AssertionError, match="at least 2 product schemas"):
            _assert_schema_isolation(s)

    def test_multi_tenant_rejects_duplicate_schemas(self) -> None:
        s = Settings(
            tenant_mode="multi",
            product_schemas=["agentportcore", "product_a", "product_a"],
            schema_isolation_enabled=True,
        )
        with pytest.raises(AssertionError, match="duplicate schemas"):
            _assert_schema_isolation(s)

    def test_multi_tenant_requires_core_schema(self) -> None:
        s = Settings(
            tenant_mode="multi",
            product_schemas=["product_a", "product_b"],
            schema_isolation_enabled=True,
        )
        with pytest.raises(AssertionError, match="core schema"):
            _assert_schema_isolation(s)

    def test_schema_isolation_disabled_skips_all_checks(self) -> None:
        s = Settings(
            tenant_mode="multi",
            product_schemas=["only_one"],
            schema_isolation_enabled=False,
        )
        _assert_schema_isolation(s)
