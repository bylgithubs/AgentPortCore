from __future__ import annotations

import asyncio
import time
from typing import Any

from agentportcore.engine.application.deps import dag_state_repository, event_bus, logger
from agentportcore.engine.application.use_cases.dag_plan import DagNode, check_cancelled, topological_sort
from agentportcore.engine.application.use_cases.llm_replan import handle_node_failure_with_replan
from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.entities.dag import DagPlan

_DAG_EXEC_SEMAPHORE: asyncio.Semaphore | None = None


def _get_dag_exec_semaphore() -> asyncio.Semaphore:
    global _DAG_EXEC_SEMAPHORE
    if _DAG_EXEC_SEMAPHORE is None:
        _DAG_EXEC_SEMAPHORE = asyncio.Semaphore(get_settings().max_parallel_runs)
    return _DAG_EXEC_SEMAPHORE


def _phase27_try_record_wave(
    run_id: str,
    wave_idx: int,
    wave: list[str],
    wave_results: list[Any],
    node_map: dict,
    elapsed_ms: int,
) -> None:
    try:
        _ss = get_settings()
        if not getattr(_ss, "enable_reflection_database", False):
            return

        completed_count = 0
        failed_count = 0
        skipped_count = 0
        node_results = []
        for nid, result in zip(wave, wave_results, strict=False):
            node = node_map.get(nid)
            if isinstance(result, Exception):
                failed_count += 1
                status = "failed"
            else:
                completed_count += 1
                status = "completed"
            node_results.append({
                "node_id": nid,
                "agent_slug": getattr(node, "agent_slug", "unknown") if node else "unknown",
                "status": status,
                "latency_ms": 0.0,
            })

        async def _do_write():
            try:
                from agentportcore.engine.domain.dynamic.services.reflection_database import ReflectionDatabase
                _rd = ReflectionDatabase(enabled=True, run_store_enabled=True, wave_store_enabled=True, vector_backend='pgvector')
                await _rd.record_wave_execution(
                    run_id=run_id, wave_index=wave_idx, iteration=0,
                    node_results=node_results,
                    completed_count=completed_count, failed_count=failed_count, skipped_count=skipped_count,
                    latency_ms=float(elapsed_ms),
                )
            except Exception:
                pass

        _loop = asyncio.get_event_loop()
        if _loop.is_running():
            _loop.create_task(_do_write())
    except Exception:
        pass


async def _execute_dag_waves(
    plan: DagPlan,
    run_handler: Any,
    cancel_checker: Any | None = None,
    *,
    run_id: str | None = None,
    complexity_level: str = "L1",
    plan_type: str = "unknown",
) -> dict[str, Any]:
    from agentportcore.engine.infrastructure import metrics

    results: dict[str, Any] = {}
    node_map = {n.node_id: n for n in plan.nodes}
    wave_semaphore = asyncio.Semaphore(get_settings().dag_wave_concurrency)
    _run_id = run_id or ""
    _wave_of_node: dict[str, int] = {}
    for _wi, _wave in enumerate(plan.waves):
        for _nid in _wave:
            _wave_of_node[_nid] = _wi

    async def _bounded_execute(node_id: str) -> Any:
        async with wave_semaphore:
            node = node_map[node_id]
            node.status = "running"
            node_start = asyncio.get_event_loop().time()
            _inst_id = getattr(node, "config_instance_id", None)
            _agent_slug = getattr(node, "agent_slug", "")
            if _run_id:
                await dag_state_repository.persist_node_state(_run_id, node_id, "running")
                try:
                    if get_settings().enable_runtime_registry:
                        from agentportcore.engine.domain.dynamic.services.capability_graph import get_capability_graph
                        _cg = get_capability_graph()
                        if _cg is not None:
                            _cg.register_heartbeat(slug=_agent_slug, instance_id=_inst_id, runtime_load=0.5)
                except Exception:
                    pass
                await event_bus.publish(
                    _run_id,
                    "dag_node_start",
                    {
                        "node_id": node_id,
                        "agent_slug": _agent_slug,
                        "instance_id": _inst_id,
                        "assigned_by": getattr(node, "assigned_by", "default"),
                        "execution_mode": getattr(node, "execution_mode", None),
                        "wave_idx": _wave_of_node.get(node_id, 0),
                    },
                )
            try:
                output = await _execute_single_node(node, results, run_handler, run_id=_run_id or None)
                node_elapsed = asyncio.get_event_loop().time() - node_start
                node.status = "completed"
                node.result = output
                results[node_id] = output
                metrics.observe(
                    "agentportcore_dag_node_duration_seconds",
                    node_elapsed,
                    labels={
                        "agent_slug": getattr(node, "agent_slug", "unknown"),
                        "plan_type": plan_type,
                        "complexity": complexity_level,
                    },
                )
                if _run_id:
                    await event_bus.publish(
                        _run_id,
                        "dag_node_completed",
                        {
                            "node_id": node_id,
                            "agent_slug": getattr(node, "agent_slug", ""),
                            "duration_ms": int(node_elapsed * 1000),
                            "success": True,
                        },
                    )
                metrics.incr(
                    "agentportcore_dag_node_completed",
                    labels={
                        "agent_slug": _agent_slug,
                        "wave_index": str(_wave_of_node.get(node_id, 0)),
                        "status": "completed",
                    },
                )
                try:
                    if get_settings().enable_runtime_registry:
                        from agentportcore.engine.domain.dynamic.services.capability_graph import get_capability_graph
                        _cg = get_capability_graph()
                        if _cg is not None:
                            _cg.update_runtime_load(slug=_agent_slug, instance_id=_inst_id, runtime_load=0.1)
                except Exception:
                    pass
                return output
            except Exception:
                raise

    for wave_idx, wave in enumerate(plan.waves):
        if await check_cancelled(cancel_checker):
            logger.info(f"DAG execution cancelled during wave {wave}")
            break

        logger.info(f"DAG wave[{wave_idx}]: executing {len(wave)} nodes (semaphore={wave_semaphore._value})")
        if _run_id:
            await event_bus.publish(
                _run_id,
                "dag_wave_start",
                {"wave_idx": wave_idx, "nodes": wave, "total_waves": len(plan.waves)},
            )
        metrics.incr(
            "agentportcore_dag_wave_start",
            labels={"wave_idx": str(wave_idx), "complexity": complexity_level},
        )

        _wave_t0 = time.perf_counter()
        wave_results = await asyncio.gather(
            *[_bounded_execute(nid) for nid in wave],
            return_exceptions=True,
        )
        _wave_elapsed_ms = int((time.perf_counter() - _wave_t0) * 1000)
        metrics.observe(
            "agentportcore_dag_wave_latency_ms",
            _wave_elapsed_ms,
            labels={"wave_idx": str(wave_idx), "complexity": complexity_level},
        )
        for node_id, result in zip(wave, wave_results, strict=False):
            node = node_map[node_id]
            if isinstance(result, Exception):
                node.status = "failed"
                node.error = str(result)
                logger.error(f"DAG node {node_id} failed: {result}")
                if _run_id:
                    await event_bus.publish(
                        _run_id,
                        "dag_node_failed",
                        {
                            "node_id": node_id,
                            "agent_slug": getattr(node, "agent_slug", ""),
                            "error": str(result)[:300],
                        },
                    )

        # ★ Phase 27: wave_execution → PostgreSQL 持久化 (fire-and-forget)
        if _run_id:
            _phase27_try_record_wave(_run_id, wave_idx, wave, wave_results, node_map, _wave_elapsed_ms)

    if plan.verify_node and not await check_cancelled(cancel_checker):
        plan.verify_node.status = "running"
        if _run_id:
            await event_bus.publish(
                _run_id,
                "dag_verify_start",
                {"verify_node_id": plan.verify_node.node_id},
            )
        _verify_pass = True
        _verify_error: str | None = None
        try:
            plan.verify_node.result = await run_handler(plan.verify_node, results)
            plan.verify_node.status = "completed"
        except Exception as exc:
            plan.verify_node.status = "failed"
            plan.verify_node.error = str(exc)
            _verify_pass = False
            _verify_error = str(exc)
            metrics.incr("agentportcore_dag_verify_failed")
        if _run_id:
            await event_bus.publish(
                _run_id,
                "dag_verify_result",
                {
                    "verify_node_id": plan.verify_node.node_id,
                    "verdict": "passed" if _verify_pass else "failed",
                    "error": _verify_error,
                },
            )

    return results


async def _execute_single_node(node: DagNode, results: dict, run_handler: Any, *, run_id: str | None = None) -> Any:
    if getattr(node, "is_subflow", False):
        from agentportcore.engine.domain.dynamic.services.subflow_executor import execute_subflow

        return await execute_subflow(
            node=node,  # type: ignore[arg-type]
            plan_outputs=results,
            blackboard=getattr(run_handler, "_blackboard", None),
            visited_subflows=getattr(run_handler, "_visited_subflows", None),
            parent_depth=getattr(run_handler, "_subflow_depth", 0),
            parent_run_id=run_id,
        )

    inputs: dict[str, Any] = {}
    from agentportcore.engine.domain.entities.task_result import task_result_to_text
    for dep_id in node.depends_on:
        if dep_id in results:
            inputs[dep_id] = task_result_to_text(results[dep_id])

    for inherit_id in getattr(node, "inherit_from", []) or []:
        if inherit_id in results and inherit_id not in inputs:
            inputs[f"inherit_{inherit_id}"] = task_result_to_text(results[inherit_id])

    if getattr(node, "fork_context", False):
        inputs["_forked"] = True
        inputs["_fork_source"] = list(results.keys())

    node_scope = getattr(node, "scope", "kernel")
    if node_scope == "kernel":
        try:
            from agentportcore.engine.domain.dynamic.services.scope_guard import scope_guard

            inputs = scope_guard.filter_state_for_scope(inputs, "kernel")
        except Exception:
            pass

    return await run_handler(node, inputs)


def _make_tracking_handler(
    *,
    run_id: str,
    base_handler: Any,
    completed_set: set[str],
    results: dict[str, Any],
    failed_collector: list[tuple[str, str, str]],
) -> Any:
    async def tracked_handler(node: Any, inputs: dict) -> Any:
        try:
            output = await base_handler(node, inputs)
            completed_set.add(node.node_id)
            results[node.node_id] = output
            return output
        except Exception as exc:
            failed_collector.append((node.node_id, str(exc)[:500], getattr(node, "agent_slug", "unknown")))
            await dag_state_repository.persist_node_state(run_id, node.node_id, "failed", error=str(exc)[:1000])
            await event_bus.publish(
                run_id,
                "dag_node_failed",
                {
                    "node_id": node.node_id,
                    "error": str(exc)[:300],
                    "agent_slug": getattr(node, "agent_slug", ""),
                },
            )
            raise

    return tracked_handler


async def execute_dag_with_replan(
    *,
    run_id: str,
    plan: Any,
    run_handler: Any,
    cancel_checker: Any = None,
    agent_context: dict | None = None,
    max_replans: int = 3,
) -> dict[str, str]:
    """带 LLM 重规划能力的 DAG 执行

    与原始 execute_dag 的区别：
    1. 节点失败时不是简单熔断跳过，而是触发 LLM 重新规划
    2. 重规划可以替换 Agent、调整依赖、新增节点
    3. 保留已成功的节点结果，只重新规划剩余部分
    4. 如果 LLM 重规划也失败，降级为简单跳过继续执行
    """
    settings = get_settings()
    use_llm_replan = settings.enable_llm_replan


    plan_type_label = (
        (agent_context or {}).get("plan_type", "unknown") if agent_context else "unknown"
    )
    complexity_label = (
        (agent_context or {}).get("complexity_level", "L1") if agent_context else "L1"
    )

    sem = _get_dag_exec_semaphore()
    async with sem:
        return await _execute_dag_with_replan_inner(
            run_id=run_id,
            plan=plan,
            run_handler=run_handler,
            cancel_checker=cancel_checker,
            agent_context=agent_context,
            max_replans=max_replans,
            plan_type_label=plan_type_label,
            complexity_label=complexity_label,
            use_llm_replan=use_llm_replan,
        )


async def _execute_dag_with_replan_inner(
    *,
    run_id: str,
    plan: Any,
    run_handler: Any,
    cancel_checker: Any,
    agent_context: dict | None,
    max_replans: int,
    plan_type_label: str,
    complexity_label: str,
    use_llm_replan: bool,
) -> dict[str, str]:
    from agentportcore.engine.infrastructure import metrics

    _start_time = time.perf_counter()
    completed: set[str] = set()
    failed_nodes_info: list[tuple[str, str, str]] = []
    all_results: dict[str, Any] = {}

    current_plan = plan
    replan_count = 0
    _failure_counts: dict[str, int] = {}
    _OSCILLATION_THRESHOLD = 3

    metrics.incr(
        "agentportcore_dag_plan_executed",
        labels={"plan_type": plan_type_label, "complexity": complexity_label},
    )

    plan_nodes = current_plan.nodes if hasattr(current_plan, "nodes") else current_plan[0]
    plan_waves = current_plan.waves if hasattr(current_plan, "waves") else current_plan[1]

    _wave_of_node: dict[str, int] = {}
    for wi, wave in enumerate(plan_waves):
        for nid in wave:
            _wave_of_node[nid] = wi

    _dag_plan_payload = {
        "primary_agent": agent_context.get("primary_agent") if agent_context else None,
        "complexity_level": (agent_context or {}).get("complexity_level", "L2") if agent_context else "L2",
        "complexity_source": (agent_context or {}).get("complexity_source", "heuristic") if agent_context else "heuristic",
        "complexity_confidence": (agent_context or {}).get("complexity_confidence", 0.5) if agent_context else 0.5,
        "plan_memory_hit": bool((agent_context or {}).get("plan_memory_hit")) if agent_context else False,
        "total_waves": len(plan_waves),
        "nodes": [
            {
                "id": n.node_id,
                "agent_slug": n.agent_slug,
                "label": getattr(n, "description", "") or n.node_id,
                "wave": _wave_of_node.get(n.node_id, 0),
                "execution_mode": getattr(n, "execution_mode", "collaborative"),
                "inherit_from": getattr(n, "inherit_from", []),
            }
            for n in plan_nodes
        ],
    }
    try:
        await event_bus.publish(run_id, "dag_plan", _dag_plan_payload)
    except Exception:
        pass

    for replan_count in range(max_replans + 1):
        if await check_cancelled(cancel_checker):
            break

        plan_nodes = current_plan.nodes if hasattr(current_plan, "nodes") else current_plan[0]
        plan_waves = current_plan.waves if hasattr(current_plan, "waves") else current_plan[1]

        actionable_nodes = [n for n in plan_nodes if n.node_id not in completed]

        if not actionable_nodes:
            break

        actionable_node_ids = {n.node_id for n in actionable_nodes}
        filtered_waves = []
        for wave in plan_waves:
            filtered = [nid for nid in wave if nid in actionable_node_ids]
            if filtered:
                filtered_waves.append(filtered)

        temp_plan = DagPlan(nodes=actionable_nodes, waves=filtered_waves)

        handler_with_tracking = _make_tracking_handler(
            run_id=run_id,
            base_handler=run_handler,
            completed_set=completed,
            results=all_results,
            failed_collector=failed_nodes_info,
        )

        try:
            await _execute_dag_waves(
                plan=temp_plan,
                run_handler=handler_with_tracking,
                cancel_checker=cancel_checker,
                run_id=run_id,
                complexity_level=complexity_label,
                plan_type=plan_type_label,
            )
        except Exception as exc:
            logger.error(f"DAG execution error: {exc}")
            break

        failed_this_round = [
            (nid, error, agent) for nid, error, agent in list(failed_nodes_info) if nid not in completed
        ]

        if not failed_this_round:
            break

        for _fid, _ferr, _fagent in failed_this_round:
            _failure_counts[_fid] = _failure_counts.get(_fid, 0) + 1

        _oscillating = [
            nid for nid, cnt in _failure_counts.items() if cnt >= _OSCILLATION_THRESHOLD
        ]
        if _oscillating:
            logger.warning(
                f"[replan-oscillation] nodes failed >= {_OSCILLATION_THRESHOLD} times: "
                f"{_oscillating}, escalating to human approval"
            )
            try:
                await event_bus.publish(
                    run_id,
                    "wf.replan_oscillation",
                    {
                        "oscillating_nodes": _oscillating,
                        "failure_counts": {n: _failure_counts[n] for n in _oscillating},
                        "threshold": _OSCILLATION_THRESHOLD,
                        "action": "escalate_to_human",
                    },
                    namespace="wf",
                )
            except Exception:
                pass
            break

        if replan_count >= max_replans or not use_llm_replan:
            logger.warning(f"max replans ({max_replans}) reached or llm_replan disabled, stopping")
            break

        last_failed_id, last_failed_error, _last_failed_agent = failed_this_round[-1]

        original_nodes_for_replan = [
            {
                "node_id": n.node_id,
                "agent_slug": n.agent_slug,
                "description": getattr(n, "description", ""),
                "depends_on": getattr(n, "depends_on", []),
            }
            for n in plan_nodes
        ]

        logger.warning(
            f"node {last_failed_id} failed, triggering replan (attempt {replan_count + 1}/{max_replans})"
        )

        _new_plan, _strategy_used = await _try_replanner_v2(
            run_id=run_id,
            plan=current_plan,
            failed_node_id=last_failed_id,
            failed_error=last_failed_error,
            replan_count=replan_count,
            max_replans=max_replans,
            agent_context=agent_context,
        )

        if _new_plan is None:
            logger.debug("[Replanner v2] returned None, falling back to llm_replan")
            _new_plan = await _try_llm_replan_fallback(
                run_id=run_id,
                plan=current_plan,
                failed_node_id=last_failed_id,
                failed_error=last_failed_error,
                original_nodes_for_replan=original_nodes_for_replan,
                completed=completed,
                all_results=all_results,
                replan_count=replan_count,
                max_replans=max_replans,
                use_llm_replan=use_llm_replan,
                uid=(agent_context or {}).get("uid"),
            )

        await _publish_replan_event(
            run_id=run_id,
            failed_node=last_failed_id,
            new_plan=_new_plan,
            replan_count=replan_count + 1,
            strategy=_strategy_used,
            reason=last_failed_error,
        )

        if _new_plan is None:
            logger.warning("replan returned empty, stopping")
            break

        try:
            from agentportcore.engine.domain.dynamic.services.scope_guard import scope_guard

            _replan_scope = scope_guard.validate_replan(current_plan, _new_plan)
            if not _replan_scope.passed:
                logger.warning(
                    f"[ScopeGuard] replan rejected: outer node immutability violated: "
                    f"{_replan_scope.violations}"
                )
                await event_bus.publish(
                    run_id,
                    "scope_violation",
                    {
                        "rejected_replan": True,
                        "violations": _replan_scope.violations,
                        "reason": "outer_node_immutability",
                    },
                )
                break

            _scope_result = scope_guard.validate_plan(_new_plan)
            if not _scope_result.passed:
                logger.warning(
                    f"[ScopeGuard] replan rejected due to scope violations: "
                    f"{_scope_result.violations}"
                )
                await event_bus.publish(
                    run_id,
                    "scope_violation",
                    {
                        "rejected_replan": True,
                        "violations": _scope_result.violations,
                    },
                )
                break

            _risk_result = scope_guard.review_replan_risk(
                original_plan=current_plan,
                new_plan=_new_plan,
            )
            if not _risk_result.passed:
                logger.warning(
                    f"[ScopeGuard] replan rejected due to risk review: "
                    f"{_risk_result.violations}"
                )
                await event_bus.publish(
                    run_id,
                    "replan_risk_rejected",
                    {
                        "rejected_replan": True,
                        "violations": _risk_result.violations,
                        "requires_human_review": True,
                    },
                )
                break
        except Exception as _sg_exc:
            logger.debug(f"[ScopeGuard] replan review skipped: {_sg_exc}")

        current_plan = _new_plan

    _dag_elapsed_ms = int((time.perf_counter() - _start_time) * 1000)
    _dag_total_nodes = len(completed) + len(failed_nodes_info)
    _dag_success = len(failed_nodes_info) == 0
    _dag_failed_count = len(failed_nodes_info)
    metrics.observe(
        "agentportcore_dag_plan_duration_ms",
        _dag_elapsed_ms,
        labels={"plan_type": plan_type_label, "complexity": complexity_label},
    )
    metrics.incr(
        "agentportcore_dag_plan_complete",
        labels={
            "plan_type": plan_type_label,
            "complexity": complexity_label,
            "success": str(_dag_success).lower(),
            "nodes_failed": str(_dag_failed_count > 0).lower(),
        },
    )
    try:
        await event_bus.publish(
            run_id,
            "dag_plan_complete",
            {
                "completed_nodes": len(completed),
                "failed_nodes": len(failed_nodes_info),
                "replan_count": replan_count,
                "success": _dag_success,
                "duration_ms": _dag_elapsed_ms,
                "total_nodes": _dag_total_nodes,
                "plan_type": plan_type_label,
                "complexity_level": complexity_label,
            },
        )
    except Exception:
        pass

    return all_results


async def _try_replanner_v2(
    *,
    run_id: str,
    plan: Any,
    failed_node_id: str,
    failed_error: str,
    replan_count: int,
    max_replans: int,
    agent_context: dict | None,
) -> DagPlan | None:
    """Phase 3 主路径：使用 Replanner (S1-S4) 做重规划."""
    try:
        from agentportcore.engine.domain.dynamic.services.replanner import Replanner
        from agentportcore.engine.domain.entities.dag import DagSession
    except Exception as exc:
        logger.debug(f"[Replanner v2] import failed: {exc}")
        return None, "import_failed"

    instance_candidates = None
    user_query = ""
    if agent_context:
        instance_candidates = agent_context.get("instance_candidates")
        user_query = agent_context.get("user_query", "")
        agent_context.get("complexity_level", "L2")

    dag_thread_id = f"session-{run_id}-{replan_count}"
    session = DagSession(
        dag_thread_id=dag_thread_id,
        dag_plan=plan,
        parent_run_id=run_id,
        instance_candidates=instance_candidates,
        user_query=user_query,
        last_error=failed_error,
        uid=(agent_context or {}).get("uid"),
    )

    try:
        def _provider():
            try:
                from agentportcore.engine.agents.registry import agent_registry
                return [a.get("id", "") for a in agent_registry.get_all()]
            except Exception:
                return []

        replanner = Replanner(
            max_replans=max_replans,
            available_agents_provider=_provider,
        )
        new_plan = await replanner.replan_on_failure(
            dag_session=session,
            failed_node_id=failed_node_id,
            reason=failed_error,
        )
        _strategy_used = replanner._last_strategy_used
        if new_plan is not None:
            for n in new_plan.nodes:
                await dag_state_repository.persist_node_state(run_id, n.node_id, "pending")
            logger.info(f"[Replanner v2] strategy={_strategy_used}, new_nodes={len(new_plan.nodes)}, waves={len(new_plan.waves)}")
        return new_plan, _strategy_used
    except Exception as exc:
        logger.warning(f"[Replanner v2] replan_on_failure failed: {exc}")
        return None, "error"


async def _try_llm_replan_fallback(
    *,
    run_id: str,
    plan: Any,
    failed_node_id: str,
    failed_error: str,
    original_nodes_for_replan: list[dict],
    completed: set[str],
    all_results: dict,
    replan_count: int,
    max_replans: int,
    use_llm_replan: bool,
    uid: str | None = None,
) -> DagPlan | None:
    """Fallback: 原有 llm_replan 路径 (非 Replanner S1-S4)."""
    try:
        from agentportcore.engine.agents.registry import agent_registry
        from agentportcore.engine.application.use_cases.llm_replan import handle_node_failure_with_replan

        available_agents = [a.get("id", "") for a in agent_registry.get_all()]

        replan_result = await handle_node_failure_with_replan(
            failed_node_id=failed_node_id,
            failed_error=failed_error,
            original_dag_nodes=original_nodes_for_replan,
            completed_results={nid: all_results.get(nid, "") for nid in completed},
            available_agents=available_agents,
            use_llm=use_llm_replan and replan_count < max_replans,
            uid=uid,
        )

        if not replan_result.success or not replan_result.new_nodes:
            return None

        new_plan_nodes = []
        for nn in replan_result.new_nodes:
            new_plan_nodes.append(
                DagNode(
                    node_id=nn["node_id"],
                    agent_slug=nn["agent_slug"],
                    description=nn.get("description", ""),
                    task_description=nn.get("task_description"),
                    depends_on=nn.get("depends_on", []),
                    config_instance_id=nn.get("config_instance_id"),
                    assigned_by=nn.get("assigned_by"),
                )
            )

        for n in new_plan_nodes:
            await dag_state_repository.persist_node_state(run_id, n.node_id, "pending")

        replanned_waves = topological_sort(new_plan_nodes)
        if replanned_waves != replan_result.new_waves:
            logger.warning(
                f"LLM replan waves corrected: LLM gave {replan_result.new_waves}, "
                f"topological_sort produced {replanned_waves}"
            )

        return DagPlan(
            nodes=new_plan_nodes,
            waves=replanned_waves,
            verify_node=getattr(plan, "verify_node", None),
        )
    except Exception as exc:
        logger.warning(f"[llm_replan fallback] failed: {exc}")
        return None


async def _publish_replan_event(
    *,
    run_id: str,
    failed_node: str,
    new_plan: DagPlan | None,
    replan_count: int,
    strategy: str = "v2_replanner",
    reason: str = "",
) -> None:
    from agentportcore.engine.infrastructure import metrics

    if new_plan is not None:
        metrics.incr(
            "agentportcore_replan_strategy_selected",
            labels={"strategy": strategy},
        )
        await event_bus.publish(
            run_id,
            "dag_replan_triggered",
            {
                "failed_node": failed_node,
                "failed_reason": reason,
                "replan_strategy": strategy,
                "new_nodes_count": len(new_plan.nodes),
                "new_waves_count": len(new_plan.waves),
                "attempt": replan_count,
                "replan_round": replan_count,
            },
        )
    else:
        metrics.incr(
            "agentportcore_replan_strategy_selected",
            labels={"strategy": "noop"},
        )


async def execute_dag_node(
    *,
    agent_slug: str,
    node_id: str,
    task_description: str = "",
    dag_thread_id: str | None = None,
    run_id: str | None = None,
    parent_output: dict[str, Any] | None = None,
    input_vars: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
    execution_mode: str = "sequential",
) -> dict[str, Any]:
    """Execute a single DAG node (agent). Used by subflows and simple flow AGENT nodes."""
    from agentportcore.engine.application.use_cases.agent_stream import run_dag_node

    ctx = context or {}
    inputs = parent_output or {}
    if input_vars:
        inputs.update(input_vars)

    node = DagNode(
        node_id=node_id,
        agent_slug=agent_slug,
        description=task_description,
        task_description=task_description,
    )

    uid = ctx.get("uid") or ctx.get("user_id") or "system"
    thread_id = dag_thread_id or run_id or f"node_{node_id}"

    try:
        from agentportcore.engine.domain.entities.task_result import task_result_to_text

        output = await run_dag_node(
            run_id=run_id or thread_id,
            node=node,
            agent_context={"user_query": task_description, "complexity_level": "L2", **ctx},
            inputs=inputs,
            thread_id=thread_id,
            uid=uid,
        )
        return {"agent_slug": agent_slug, "status": "completed", "output": task_result_to_text(output)}
    except Exception as exc:
        return {"agent_slug": agent_slug, "status": "failed", "error": str(exc)}