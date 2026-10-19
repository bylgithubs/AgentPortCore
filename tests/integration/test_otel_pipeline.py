from __future__ import annotations

import os

import pytest


def test_otel_collector_config_parses():
    import yaml

    config_path = os.path.join("deploy", "observability", "otel-collector-config.yaml")
    if not os.path.exists(config_path):
        pytest.skip(f"otel config not found: {config_path}")

    with open(config_path) as f:
        cfg = yaml.safe_load(f)

    assert "receivers" in cfg
    assert "exporters" in cfg
    assert "service" in cfg


def test_otel_receivers_otlp():
    import yaml

    config_path = os.path.join("deploy", "observability", "otel-collector-config.yaml")
    if not os.path.exists(config_path):
        pytest.skip(f"otel config not found: {config_path}")

    with open(config_path) as f:
        cfg = yaml.safe_load(f)

    receivers = cfg.get("receivers", {})
    assert any("otlp" in k for k in receivers.keys()), "should have otlp receiver"


def test_tempo_compose_profile():
    compose_path = os.path.join("deploy", "observability", "tempo-compose.yml")
    if not os.path.exists(compose_path):
        pytest.skip(f"tempo compose not found: {compose_path}")

    import yaml

    with open(compose_path) as f:
        cfg = yaml.safe_load(f)

    services = cfg.get("services", {})
    assert any("tempo" in k for k in services.keys()), "should have tempo service"
