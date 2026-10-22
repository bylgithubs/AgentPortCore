from agentportcore.shared.engine_registry import get_engine_registry, register_default_engines


def test_register_default_engines_no_hardcoded():
    register_default_engines()
    reg = get_engine_registry()
    slugs = reg.list_slugs()
    assert isinstance(slugs, list)


def test_engine_registry_register_and_get():
    class _FakeAdapter:
        pass

    reg = get_engine_registry()
    reg.register("test_engine", _FakeAdapter())
    assert reg.get("test_engine") is not None
    reg.unregister("test_engine")
    assert reg.get("test_engine") is None
