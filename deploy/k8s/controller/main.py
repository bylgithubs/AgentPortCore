from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any

import aiohttp
from kubernetes import client, config, watch
from kubernetes.client.rest import ApiException

logger = logging.getLogger(__name__)

GROUP = "agentportcore.io"
VERSION = "v1alpha1"
PLURAL_AGENTRUNS = "agentruns"
PLURAL_AGENTFLOWS = "agentflows"
PLURAL_AGENTTENANTS = "agenttenants"

_API_POLL_INTERVAL = 15


class AgentPortCoreController:
    """Kubernetes Operator controller for AgentPortCore CRDs.

    Reconciles AgentRun / AgentFlow / AgentTenant CRDs against the AgentPortCore API:
      - AgentRun ADDED → POST /runs → write run_id back to CRD status
      - AgentRun MODIFIED → poll GET /runs/{id} → sync phase/status
      - AgentRun DELETED → POST /runs/{id}/cancel

    Usage:
        controller = AgentPortCoreController(namespace="agentportcore", api_base="http://agentportcore-api:5050")
        asyncio.run(controller.run())
    """

    def __init__(
        self,
        namespace: str = "agentportcore",
        api_base: str | None = None,
        poll_interval: int = _API_POLL_INTERVAL,
    ) -> None:
        self.namespace = namespace
        self.api_base = (api_base or os.environ.get("AGENTPORTCORE_API", "http://agentportcore-api:5050")).rstrip("/")
        self.poll_interval = poll_interval
        self._stop_event = asyncio.Event()
        self._active_runs: dict[str, asyncio.Task] = {}

    async def run(self) -> None:
        try:
            config.load_incluster_config()
        except config.ConfigException:
            config.load_kube_config()

        crd_api = client.CustomObjectsApi()

        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as http:
            self._http = http
            tasks = [
                self._watch_resource(crd_api, PLURAL_AGENTRUNS, self._reconcile_agentrun),
                self._watch_resource(crd_api, PLURAL_AGENTFLOWS, self._reconcile_agentflow),
                self._watch_resource(crd_api, PLURAL_AGENTTENANTS, self._reconcile_agenttenant),
            ]
            try:
                await asyncio.gather(*tasks)
            finally:
                for t in self._active_runs.values():
                    t.cancel()

    def stop(self) -> None:
        self._stop_event.set()

    async def _watch_resource(
        self,
        api: client.CustomObjectsApi,
        plural: str,
        handler: Any,
    ) -> None:
        handler_async = handler if asyncio.iscoroutinefunction(handler) else None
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
                    if handler_async:
                        await handler_async(event, api)
                    else:
                        await loop.run_in_executor(None, handler, event, api)
            except ApiException as exc:
                logger.error(f"API error watching {plural}: {exc}")
                await asyncio.sleep(5)
            except Exception as exc:
                logger.error(f"Unexpected error watching {plural}: {exc}")
                await asyncio.sleep(5)

    async def _reconcile_agentrun(self, event: dict[str, Any], api: client.CustomObjectsApi) -> None:
        event_type = event.get("type")
        obj = event.get("object", {})
        metadata = obj.get("metadata", {})
        name = metadata.get("name", "<unknown>")
        spec = obj.get("spec", {})
        status = obj.get("status", {})

        logger.info(f"[AgentRun] {event_type}: {name} phase={status.get('phase')} agent={spec.get('agentId')}")

        if event_type == "ADDED":
            task = asyncio.create_task(self._handle_agentrun_create(name, spec, api))
            self._active_runs[name] = task
        elif event_type == "DELETED":
            await self._handle_agentrun_delete(name, status, api)
            task = self._active_runs.pop(name, None)
            if task:
                task.cancel()

    async def _reconcile_agentflow(self, event: dict[str, Any], api: client.CustomObjectsApi) -> None:
        event_type = event.get("type")
        obj = event.get("object", {})
        metadata = obj.get("metadata", {})
        name = metadata.get("name", "<unknown>")
        spec = obj.get("spec", {})
        status = obj.get("status", {})

        logger.info(f"[AgentFlow] {event_type}: {name} nodes={len(spec.get('nodes', []))} phase={status.get('phase')}")

        if event_type == "ADDED":
            await self._handle_flow_create(name, metadata, spec, api)
        elif event_type == "DELETED":
            await self._handle_flow_delete(name, status, api)

    async def _handle_flow_create(
        self,
        name: str,
        metadata: dict[str, Any],
        spec: dict[str, Any],
        api: client.CustomObjectsApi,
    ) -> None:
        nodes = spec.get("nodes", [])
        tenant = spec.get("tenant") or metadata.get("namespace")
        payload: dict[str, Any] = {
            "name": name,
            "nodes": nodes,
        }
        if tenant:
            payload["tenant"] = tenant

        logger.info(f"[AgentFlow:{name}] POST {self.api_base}/flows ({len(nodes)} nodes)")
        try:
            async with self._http.post(f"{self.api_base}/flows", json=payload) as resp:
                body = await resp.json()
        except Exception as exc:
            logger.error(f"[AgentFlow:{name}] create failed: {exc}")
            await self._patch_flow_status(api, name, {"phase": "Failed", "error": str(exc)})
            return

        if resp.status not in (200, 201):
            logger.error(f"[AgentFlow:{name}] API error {resp.status}: {body}")
            await self._patch_flow_status(api, name, {"phase": "Failed", "error": json.dumps(body)[:500]})
            return

        flow_id = body.get("id") or body.get("flow_id")
        logger.info(f"[AgentFlow:{name}] created flow_id={flow_id}")

        await self._patch_flow_status(
            api,
            name,
            {
                "phase": "Created",
                "flowId": flow_id,
                "nodesCount": len(nodes),
                "tenant": tenant,
            },
        )

        if flow_id:
            await self._poll_flow_status(name, flow_id, api)

    async def _poll_flow_status(self, crd_name: str, flow_id: str, api: client.CustomObjectsApi) -> None:
        terminal = {"Completed", "Failed", "Cancelled"}
        while not self._stop_event.is_set():
            try:
                async with self._http.get(f"{self.api_base}/flows/{flow_id}") as resp:
                    if resp.status == 404:
                        await self._patch_flow_status(api, crd_name, {"phase": "Failed", "error": "flow not found"})
                        return
                    body = await resp.json()
            except Exception as exc:
                logger.warning(f"[AgentFlow:{crd_name}] poll: {exc}")
                await asyncio.sleep(self.poll_interval)
                continue

            nodes_status = body.get("nodes_status") or {}
            phase = body.get("status", "")
            patch: dict[str, Any] = {
                "phase": self._map_phase(phase) if phase else "Running",
                "nodesStatus": nodes_status,
            }
            if body.get("completed_at"):
                patch["completedAt"] = body["completed_at"]
            await self._patch_flow_status(api, crd_name, patch)

            if phase in terminal or patch["phase"] in terminal:
                return

            await asyncio.sleep(self.poll_interval)

    async def _handle_flow_delete(self, name: str, status: dict[str, Any], api: client.CustomObjectsApi) -> None:
        flow_id = status.get("flowId")
        if not flow_id:
            return
        try:
            async with self._http.delete(f"{self.api_base}/flows/{flow_id}") as resp:
                if resp.status not in (200, 204, 404):
                    logger.warning(f"[AgentFlow:{name}] delete {resp.status}")
        except Exception as exc:
            logger.warning(f"[AgentFlow:{name}] delete error: {exc}")

    async def _patch_flow_status(self, api: client.CustomObjectsApi, name: str, patch: dict[str, Any]) -> None:
        try:
            api.patch_namespaced_custom_object_status(
                GROUP, VERSION, self.namespace, PLURAL_AGENTFLOWS, name, {"status": patch}
            )
        except ApiException as exc:
            logger.warning(f"[AgentFlow:{name}] patch status failed: {exc}")

    async def _reconcile_agenttenant(self, event: dict[str, Any], api: client.CustomObjectsApi) -> None:
        event_type = event.get("type")
        obj = event.get("object", {})
        metadata = obj.get("metadata", {})
        name = metadata.get("name", "<unknown>")
        spec = obj.get("spec", {})

        logger.info(f"[AgentTenant] {event_type}: {name} plan={spec.get('plan')}")

        if event_type == "ADDED":
            await self._handle_tenant_create(name, metadata, spec, api)
        elif event_type == "DELETED":
            await self._handle_tenant_delete(name, api)

    async def _handle_tenant_create(
        self,
        name: str,
        metadata: dict[str, Any],
        spec: dict[str, Any],
        api: client.CustomObjectsApi,
    ) -> None:
        core = client.CoreV1Api()
        namespace = self.namespace
        tenant_id = spec.get("name", name)
        plan = spec.get("plan", "free")
        quota = spec.get("quota", {})

        labels = {
            "app.kubernetes.io/name": "agentportcore",
            "app.kubernetes.io/component": "tenant",
            "agentportcore.io/tenant": tenant_id,
            "agentportcore.io/plan": plan,
        }

        configmap_name = f"agentportcore-tenant-{tenant_id}"
        configmap_body = client.V1ConfigMap(
            metadata=client.V1ObjectMeta(name=configmap_name, labels=labels),
            data={
                "tenant.yaml": json.dumps(
                    {
                        "tenant_id": tenant_id,
                        "plan": plan,
                        "quota": quota,
                    },
                    indent=2,
                ),
                "created_by": "agentportcore-controller",
            },
        )

        try:
            core.create_namespaced_config_map(namespace, configmap_body)
            logger.info(f"[AgentTenant:{name}] ConfigMap {configmap_name} created")
        except client.ApiException as exc:
            if exc.status != 409:
                logger.warning(f"[AgentTenant:{name}] ConfigMap create failed: {exc}")

        api_key_hash = f"placeholder-{tenant_id}-{os.urandom(4).hex()}"
        secret_name = f"agentportcore-tenant-{tenant_id}-api-key"
        secret_body = client.V1Secret(
            metadata=client.V1ObjectMeta(name=secret_name, labels=labels),
            string_data={"api_key_hash": api_key_hash, "tenant_id": tenant_id},
            type="Opaque",
        )

        try:
            core.create_namespaced_secret(namespace, secret_body)
            logger.info(f"[AgentTenant:{name}] Secret {secret_name} created")
        except client.ApiException as exc:
            if exc.status != 409:
                logger.warning(f"[AgentTenant:{name}] Secret create failed: {exc}")

        await self._patch_status(
            api,
            name,
            {
                "active": True,
                "apiKeyHash": api_key_hash[:16] + "...",
                "configMap": configmap_name,
                "secretRef": secret_name,
            },
        )

    async def _handle_tenant_delete(self, name: str, api: client.CustomObjectsApi) -> None:
        core = client.CoreV1Api()
        namespace = self.namespace
        tenant_id = name

        for kind, ref in [
            ("configmap", f"agentportcore-tenant-{tenant_id}"),
            ("secret", f"agentportcore-tenant-{tenant_id}-api-key"),
        ]:
            try:
                if kind == "configmap":
                    core.delete_namespaced_config_map(ref, namespace)
                else:
                    core.delete_namespaced_secret(ref, namespace)
                logger.info(f"[AgentTenant:{name}] deleted {kind}/{ref}")
            except client.ApiException as exc:
                if exc.status != 404:
                    logger.warning(f"[AgentTenant:{name}] delete {kind} failed: {exc}")

    async def _handle_agentrun_create(self, name: str, spec: dict[str, Any], api: client.CustomObjectsApi) -> None:
        query = spec.get("query") or spec.get("message", "")
        agent_id = spec.get("agentId") or spec.get("agentSlug") or "ChatbotAgent"
        uid = spec.get("userId") or spec.get("uid") or f"k8s-{name}"
        project_id = spec.get("projectId")

        payload: dict[str, Any] = {
            "message": query,
            "agent_slug": agent_id,
            "uid": uid,
        }
        if project_id:
            payload["project_id"] = project_id
        if spec.get("threadId"):
            payload["thread_id"] = spec["threadId"]

        logger.info(f"[AgentRun:{name}] POST {self.api_base}/runs agent={agent_id}")
        try:
            async with self._http.post(f"{self.api_base}/runs", json=payload) as resp:
                body = await resp.json()
        except Exception as exc:
            logger.error(f"[AgentRun:{name}] create failed: {exc}")
            await self._patch_status(api, name, {"phase": "Failed", "error": str(exc)})
            return

        if resp.status != 200:
            logger.error(f"[AgentRun:{name}] API error {resp.status}: {body}")
            await self._patch_status(api, name, {"phase": "Failed", "error": json.dumps(body)[:500]})
            return

        run_id = body.get("run_id") or body.get("id")
        thread_id = body.get("thread_id")
        logger.info(f"[AgentRun:{name}] created run_id={run_id} thread_id={thread_id}")

        await self._patch_status(
            api,
            name,
            {
                "phase": "Running",
                "runId": run_id,
                "threadId": thread_id,
                "createdAt": body.get("created"),
            },
        )

        if run_id:
            await self._poll_run_status(name, run_id, api)

    async def _poll_run_status(self, crd_name: str, run_id: str, api: client.CustomObjectsApi) -> None:
        terminal_states = {"Completed", "Failed", "Cancelled", "Canceled", "TIMEOUT", "ERROR"}
        while not self._stop_event.is_set():
            try:
                async with self._http.get(f"{self.api_base}/runs/{run_id}") as resp:
                    if resp.status == 404:
                        await self._patch_status(api, crd_name, {"phase": "Failed", "error": "run not found"})
                        return
                    body = await resp.json()
            except Exception as exc:
                logger.warning(f"[AgentRun:{crd_name}] poll error: {exc}")
                await asyncio.sleep(self.poll_interval)
                continue

            api_status = body.get("status", "")
            if api_status:
                phase = self._map_phase(api_status)
                patch: dict[str, Any] = {"phase": phase, "runStatus": api_status}
                if body.get("finished_at"):
                    patch["finishedAt"] = body["finished_at"]
                if body.get("token_usage"):
                    patch["tokenUsage"] = body["token_usage"]
                await self._patch_status(api, crd_name, patch)

                if phase in terminal_states or api_status.lower() in {s.lower() for s in terminal_states}:
                    logger.info(f"[AgentRun:{crd_name}] terminal phase={phase}")
                    return

            await asyncio.sleep(self.poll_interval)

    async def _handle_agentrun_delete(self, name: str, status: dict[str, Any], api: client.CustomObjectsApi) -> None:
        run_id = status.get("runId")
        if not run_id:
            logger.info(f"[AgentRun:{name}] no runId, skip cancel")
            return
        logger.info(f"[AgentRun:{name}] cancel run_id={run_id}")
        try:
            async with self._http.post(f"{self.api_base}/runs/{run_id}/cancel") as resp:
                if resp.status not in (200, 202, 404, 409):
                    body = await resp.text()
                    logger.warning(f"[AgentRun:{name}] cancel {resp.status}: {body[:200]}")
        except Exception as exc:
            logger.warning(f"[AgentRun:{name}] cancel error: {exc}")

    @staticmethod
    def _map_phase(api_status: str) -> str:
        s = api_status.lower()
        if s in {"pending", "queued"}:
            return "Pending"
        if s in {"running", "in_progress"}:
            return "Running"
        if s in {"completed", "done", "success"}:
            return "Completed"
        if s in {"failed", "error", "exception"}:
            return "Failed"
        if s in {"cancelled", "canceled", "timeout"}:
            return "Cancelled"
        return api_status.title()

    async def _patch_status(self, api: client.CustomObjectsApi, name: str, patch: dict[str, Any]) -> None:
        body = {"status": patch}
        try:
            api.patch_namespaced_custom_object_status(GROUP, VERSION, self.namespace, PLURAL_AGENTRUNS, name, body)
        except ApiException as exc:
            logger.warning(f"[AgentRun:{name}] patch status failed: {exc}")


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    controller = AgentPortCoreController(
        namespace=os.environ.get("WATCH_NAMESPACE", "agentportcore"),
        api_base=os.environ.get("AGENTPORTCORE_API", "http://agentportcore-api:5050"),
    )
    try:
        asyncio.run(controller.run())
    except KeyboardInterrupt:
        controller.stop()


if __name__ == "__main__":
    main()
