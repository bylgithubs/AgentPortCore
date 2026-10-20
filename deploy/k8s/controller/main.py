from __future__ import annotations

import asyncio
import logging
from typing import Any

from kubernetes import client, config, watch
from kubernetes.client.rest import ApiException

logger = logging.getLogger(__name__)

GROUP = "agentmesh.io"
VERSION = "v1alpha1"
PLURAL_AGENTRUNS = "agentruns"
PLURAL_AGENTFLOWS = "agentflows"
PLURAL_AGENTTENANTS = "agenttenants"


class AgentMeshController:
    """Kubernetes Operator controller for AgentMesh CRDs.

    Watches AgentRun / AgentFlow / AgentTenant custom resources
    and reconciles their state against the AgentMesh API backend.

    Usage:
        controller = AgentMeshController(namespace="agentmesh")
        asyncio.run(controller.run())
    """

    def __init__(self, namespace: str = "agentmesh", api_base: str = "http://agentmesh-api:5050") -> None:
        self.namespace = namespace
        self.api_base = api_base.rstrip("/")
        self._stop_event = asyncio.Event()

    async def run(self) -> None:
        config.load_incluster_config()
        crd_api = client.CustomObjectsApi()
        tasks = [
            self._watch_resource(crd_api, PLURAL_AGENTRUNS, self._reconcile_agentrun),
            self._watch_resource(crd_api, PLURAL_AGENTFLOWS, self._reconcile_agentflow),
            self._watch_resource(crd_api, PLURAL_AGENTTENANTS, self._reconcile_agenttenant),
        ]
        await asyncio.gather(*tasks)

    def stop(self) -> None:
        self._stop_event.set()

    async def _watch_resource(
        self,
        api: client.CustomObjectsApi,
        plural: str,
        handler: Any,
    ) -> None:
        loop = asyncio.get_event_loop()
        w = watch.Watch()
        while not self._stop_event.is_set():
            try:
                stream = w.stream(
                    api.list_namespaced_custom_object,
                    GROUP,
                    VERSION,
                    self.namespace,
                    plural,
                )
                for event in stream:
                    if self._stop_event.is_set():
                        break
                    await loop.run_in_executor(None, handler, event)
            except ApiException as exc:
                logger.error(f"API error watching {plural}: {exc}")
                await asyncio.sleep(5)
            except Exception as exc:
                logger.error(f"Unexpected error watching {plural}: {exc}")
                await asyncio.sleep(5)

    def _reconcile_agentrun(self, event: dict[str, Any]) -> None:
        event_type = event.get("type")
        obj = event.get("object", {})
        metadata = obj.get("metadata", {})
        name = metadata.get("name", "<unknown>")
        spec = obj.get("spec", {})
        status = obj.get("status", {})

        logger.info(f"[AgentRun] {event_type}: {name} phase={status.get('phase')} agent={spec.get('agentId')}")

        if event_type == "ADDED":
            self._handle_agentrun_create(name, spec)
        elif event_type == "MODIFIED":
            self._handle_agentrun_update(name, spec, status)
        elif event_type == "DELETED":
            self._handle_agentrun_delete(name)

    def _reconcile_agentflow(self, event: dict[str, Any]) -> None:
        event_type = event.get("type")
        obj = event.get("object", {})
        name = obj.get("metadata", {}).get("name", "<unknown>")
        logger.info(f"[AgentFlow] {event_type}: {name}")

    def _reconcile_agenttenant(self, event: dict[str, Any]) -> None:
        event_type = event.get("type")
        obj = event.get("object", {})
        name = obj.get("metadata", {}).get("name", "<unknown>")
        logger.info(f"[AgentTenant] {event_type}: {name}")

    def _handle_agentrun_create(self, name: str, spec: dict[str, Any]) -> None:
        logger.info(f"Creating AgentRun {name}: query={spec.get('query', '')[:60]} agent={spec.get('agentId')}")

    def _handle_agentrun_update(self, name: str, spec: dict[str, Any], status: dict[str, Any]) -> None:
        logger.info(f"Updating AgentRun {name}: phase {status.get('phase')} runId={status.get('runId')}")

    def _handle_agentrun_delete(self, name: str) -> None:
        logger.info(f"Deleting AgentRun {name}")
