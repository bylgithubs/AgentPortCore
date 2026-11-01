from __future__ import annotations

import os

os.environ.setdefault("AGENTPORTCORE_DB_URL", "postgresql+asyncpg://agentportcore:agentportcore@localhost:5432/agentportcore")
os.environ.setdefault("AGENTPORTCORE_ENABLE_SUPERVISOR_LOOP", "true")
os.environ.setdefault("AGENTPORTCORE_ENABLE_PATCH_APPLICATOR_V2", "true")
os.environ.setdefault("AGENTPORTCORE_ENABLE_REFLECTION_DATABASE", "true")
os.environ.setdefault("AGENTPORTCORE_ENABLE_OTEL_FULL_CHAIN", "true")