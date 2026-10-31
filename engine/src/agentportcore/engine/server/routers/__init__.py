from .advanced import router as advanced_router
from .agent_config import router as agent_config_router
from .core import router as core_router
from .flows import router as flows_router
from .knowledge import router as knowledge_router
from .multimodal import router as multimodal_router
from .observability import router as observability_router
from .platform import router as platform_router
from .protocol import router as protocol_router
from .supervisor import router as supervisor_router
from .tools import router as tools_router

API_ROUTERS = [
    core_router,
    agent_config_router,
    tools_router,
    knowledge_router,
    multimodal_router,
    flows_router,
    platform_router,
    observability_router,
    advanced_router,
    supervisor_router,
]

PROTOCOL_ROUTERS = [
    protocol_router,
]
