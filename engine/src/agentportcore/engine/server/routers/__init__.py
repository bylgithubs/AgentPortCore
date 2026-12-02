from .advanced import router as advanced_router
from .a2a_tasks import router as a2a_tasks_router
from .agent_config import router as agent_config_router
from .auth import router as auth_router
from .core import router as core_router
from .dag_canvas import router as dag_canvas_router
from .flows import router as flows_router
from .iam import router as iam_router
from .knowledge import router as knowledge_router
from .multimodal import router as multimodal_router
from .observability import router as observability_router
from .orchestrator import router as orchestrator_router
from .platform import router as platform_router
from .protocol import router as protocol_router
from .supervisor import router as supervisor_router
from .swarm_status import router as swarm_status_router
from .tools import router as tools_router

API_ROUTERS = [
    auth_router,
    core_router,
    orchestrator_router,
    agent_config_router,
    tools_router,
    knowledge_router,
    multimodal_router,
    flows_router,
    platform_router,
    iam_router,
    observability_router,
    advanced_router,
    supervisor_router,
    swarm_status_router,
]

# Phase 26/31: 生产级 API —— 需要开关启用, 不在默认 API_ROUTERS 中
PHASE26_API_ROUTERS = [
    a2a_tasks_router,
]

PHASE31_API_ROUTERS = [
    dag_canvas_router,
]

PROTOCOL_ROUTERS = [
    protocol_router,
]
