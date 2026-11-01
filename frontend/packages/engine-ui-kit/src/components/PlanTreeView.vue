<template>
    <div class="plan-tree-view" v-if="tree">
        <div class="pt-header">
            <span class="pt-title">PlanTree</span>
            <span class="pt-meta">{{ tree.total_nodes }} nodes · {{ tree.total_waves }} waves · max depth {{ tree.max_depth }}</span>
        </div>
        <div class="pt-root">
            <div class="pt-node pt-root-node">
                <span class="pt-n-id">📋 {{ tree.root.node_id }}</span>
                <span v-if="tree.root.agent_slug" class="pt-n-agent">{{ tree.root.agent_slug }}</span>
                <span v-if="tree.root.status" class="pt-n-status" :class="'pt-status-' + tree.root.status">{{ tree.root.status }}</span>
            </div>
        </div>
        <div v-if="tree.root.children && tree.root.children.length" class="pt-children">
            <div v-for="child in tree.root.children" :key="child.node_id" class="pt-node pt-child" :class="'pt-child-wave-' + (child.wave_index ?? 0)">
                <span class="pt-n-w" v-if="child.wave_index">W{{ child.wave_index }}</span>
                <span class="pt-n-id">{{ child.node_id }}</span>
                <span v-if="child.agent_slug" class="pt-n-agent">{{ child.agent_slug }}</span>
                <span v-if="child.sub_plan_id" class="pt-n-sub">⊳ {{ child.sub_plan_id }}</span>
                <span v-if="child.status" class="pt-n-status" :class="'pt-status-' + child.status">{{ child.status }}</span>
            </div>
        </div>
    </div>
</template>

<script setup lang="ts">
import type { PlanTreeView } from '../types/manifestV2'

defineProps<{
    tree: PlanTreeView | null
}>()
</script>

<style scoped>
.plan-tree-view { background: #1a1a2e; border-radius: 8px; padding: 12px 16px; font-size: 12px; color: #e0e0e0; }
.pt-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }
.pt-title { font-weight: 600; font-size: 13px; }
.pt-meta { font-size: 10px; color: #888; }
.pt-root-node { background: #2d2d44; padding: 8px 12px; border-radius: 6px; font-weight: 600; margin-bottom: 6px; }
.pt-children { padding-left: 12px; border-left: 2px solid #3d3d5c; }
.pt-child { display: flex; gap: 6px; align-items: center; padding: 5px 10px; margin: 3px 0; background: #252540; border-radius: 4px; font-size: 11px; }
.pt-n-id { font-family: monospace; }
.pt-n-w { background: #3d3d5c; padding: 1px 5px; border-radius: 3px; font-size: 9px; }
.pt-n-sub { color: #f39c12; }
.pt-n-status { padding: 1px 6px; border-radius: 3px; font-size: 9px; }
.pt-status-completed { background: #27ae60; }
.pt-status-failed { background: #c0392b; }
.pt-status-running { background: #2980b9; }
.pt-status-pending { background: #7f8c8d; }
</style>