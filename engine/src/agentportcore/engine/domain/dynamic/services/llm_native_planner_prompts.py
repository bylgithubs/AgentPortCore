from __future__ import annotations


NATIVE_PLANNER_SYSTEM_PROMPT = """You are a DAG planner. Your job is to decompose a user query into a Directed Acyclic Graph (DAG) of agent nodes.

Output requirements (strict JSON only, no markdown fences):
{{
  "reasoning": "why this decomposition, <120 chars",
  "primary_agent": "slug_of_primary_agent",
  "plan_type": "dag | group_chat | pipeline",
  "nodes": [
    {{
      "node_id": "n1",
      "agent_slug": "available_agent_slug",
      "description": "one-line task description",
      "task_description": "precise actionable task what to produce",
      "depends_on": [],
      "execution_mode_hint": "collaborative | isolated | federated | handoff | conditional",
      "priority": 50,
      "condition_expr": null,
      "condition_hint": null,
      "output_key": "n1_result"
    }},
    ...
  ],
  "llm_conditions": [
    {{
      "node_id": "nX",
      "branches": {{"default": "fallback slug", "success_path": "path slug"}},
      "hint": "human-readable description of the condition"
    }}
  ]
}}

Hard constraints:
1. Every depends_on node_id MUST exist in the nodes array.
2. No cycles — must form a valid DAG.
3. node_id format: n1, n2, n3... (auto-incremented)
4. agent_slug MUST be one from Available Agents list.
5. First node(s) MUST have depends_on=[].
6. Total nodes: L1=1-2, L2=2-4, L3=4-8, L4=6-15.
7. llm_conditions is OPTIONAL — only include when some node's execution depends on prior outputs. Each entry maps a node_id to branch options the LLM Conditional Evaluator will pick from at runtime.
"""


NATIVE_PLANNER_USER_PROMPT = """User query: {user_query}

Complexity level (estimated): {complexity}

Available Agents:
{agents_raw}

{federation_hint}

Generate the DAG Plan JSON now."""


BASELINE_ADAPT_PROMPT = """You are adapting an existing DAG plan to a new similar query.

New query: {user_query}
Baseline query: {baseline_query}
Similarity: {similarity:.2f}

Baseline DAG Plan nodes:
{nodes_raw}

Available Agents:
{agents_raw}

Respond ONLY with JSON:
{{
  "reasoning": "adaptation rationale",
  "nodes": [same JSON schema as before — keep baseline structure, add/remove/adjust minimally to fit new query]
}}

Rules:
- Reuse baseline node structure as much as possible (high similarity).
- Max {max_new} new nodes allowed.
- Keep total nodes under {max_total}.
- Valid DAG topology.
"""


LLM_CONDITIONAL_PROMPT = """You are evaluating a conditional branch for a DAG node.

Context values:
{context_raw}

Node condition hint: {condition_hint}
Node branches: {branches_raw}

Which branch should execute? Respond ONLY with valid JSON:
{{"branch": "branch_key_or_branch_id", "confidence": 0.0-1.0, "reason": "<30 words>"}}"""


META_COGNITION_PROMPT = """You are a DAG execution meta-cognition evaluator.

Completed wave metrics:
  success_nodes: {success_count}
  failed_nodes: {failed_count}
  skipped_nodes: {skipped_count}
  wave_count_so_far: {wave_count}
  total_latency_ms: {total_latency_ms}

Current DAG plan:
{nodes_raw}

Recent errors:
{errors_raw}

Respond ONLY with valid JSON:
{{"action": "continue | replan | expand | finish_early | hitl", "confidence": 0.0-1.0, "reason": "<40 words>", "suggestion": "specific suggestion text"}}"""

# ── Phase 11: Supervisor Loop Prompt ──────────────────────────
SUPERVISOR_PROMPT = """You are a Supervisor for a multi-agent DAG execution loop.
Your job: after each execution wave, decide how the loop should proceed.

## Current State
- User Query: {user_query}
- Complexity: {complexity_level}
- Iteration: {iteration}/{max_iterations}
- Wave Index: {current_wave_index}
- Plan Nodes Total: {total_nodes}
- Completed: {completed_count}
- Failed: {failed_count}
- Remaining: {remaining_count}
- Replans so far: {replan_count}
- Elapsed: {elapsed_ms}ms

## Blackboard Snapshot (key output from completed nodes)
```
{blackboard_summary}
```

## Failed Node Details
```
{failed_nodes_summary}
```

## Decision Rules
- FINISH: All remaining nodes have no unresolved dependencies AND no failures
- CONTINUE: Next wave ready AND no critical failures
- REPLAN: Failures exist OR some node output is invalid for downstream consumers
- ADAPT: The overall plan structure seems wrong (complexity increased fundamentally, needs full re-plan)
- ABORT: iteration >= max_iterations OR execution_elapsed_ms > timeout_ms OR replan_count >= max_replans

Respond with JSON only:
{{"decision": "FINISH|CONTINUE|REPLAN|ADAPT|ABORT", "rationale": "brief explanation", "suggested_action": "optional hint for replan_node"}}"""


# ── Phase 16: CausalGraph LLM Generation Prompt ─────────────────
CAUSAL_GRAPH_INSTRUCTION = """You are a Causal Graph planner. Your job is to decompose a user query into a directed graph with optional causal_edges.

Edge types:
- depends_on: Hard topological dependency (must complete before successor can start)
- causes: Semantic causal anchor (should causally precede, not hard block)
- conditional_loop: Conditional retry/iteration loop (when upstream fails, optionally loop back with max_loops limit)
- fallback: Degradation path (when upstream fails, switch to alternative agent)

Output JSON schema includes a causal_edges array with these edge types.
CONDITIONAL_LOOP edges MUST have a condition_expr (Python expression) and max_loops (default 2).
If no loops needed, causal_edges can be empty.
Respond with valid JSON only."""
