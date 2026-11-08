import pytest
from agentportcore.engine.domain.ports.knowledge_base import (
    KBSearchPort,
    KBVersionPort,
    KnowledgeBasePort,
)
from agentportcore.engine.infrastructure.knowledge.adapter import PostgresKnowledgeBaseAdapter


def test_adapter_is_runtime_checkable():
    assert isinstance(PostgresKnowledgeBaseAdapter(), KnowledgeBasePort)


def test_adapter_satisfies_parent_protocols():
    inst = PostgresKnowledgeBaseAdapter()
    assert isinstance(inst, KBSearchPort)
    assert isinstance(inst, KBVersionPort)


def test_all_protocol_methods_implemented():
    import inspect

    proto_methods = {name for name, _ in inspect.getmembers(KnowledgeBasePort) if not name.startswith("_")}
    adapter = PostgresKnowledgeBaseAdapter()
    adapter_methods = {name for name, _ in inspect.getmembers(adapter) if not name.startswith("_")}
    missing = proto_methods - adapter_methods
    assert not missing, f"adapter missing Protocol methods: {missing}"


@pytest.mark.asyncio
async def test_all_protocol_methods_are_async():
    import inspect

    adapter = PostgresKnowledgeBaseAdapter()
    proto_methods = [name for name, _ in inspect.getmembers(KnowledgeBasePort) if not name.startswith("_")]
    for name in proto_methods:
        method = getattr(adapter, name, None)
        assert method is not None, f"missing method {name}"
        assert inspect.iscoroutinefunction(method), f"{name} should be async"


def test_no_adapter_extra_public_methods():
    import inspect

    proto_methods = {name for name, _ in inspect.getmembers(KnowledgeBasePort) if not name.startswith("_")}
    adapter = PostgresKnowledgeBaseAdapter()
    adapter_methods = {
        name for name, _ in inspect.getmembers(adapter) if not name.startswith("_") and callable(getattr(adapter, name))
    }
    extra = adapter_methods - proto_methods
    assert not extra, f"adapter has extra public methods not in Protocol: {extra}"


def test_acl_adapter_also_runtime_checkable():
    from agentportcore.engine.domain.ports.acl import ACLPort
    from agentportcore.engine.infrastructure.postgres.permission_adapter import PostgresPermissionAdapter

    assert isinstance(PostgresPermissionAdapter(), ACLPort)