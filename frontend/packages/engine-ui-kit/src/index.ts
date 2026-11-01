export { default as RunBadge } from './components/RunBadge.vue'
export { default as AgentCard } from './components/AgentCard.vue'
export { default as ErrorBoundary } from './components/ErrorBoundary.vue'
export { default as PlanStatusBadge } from './components/PlanStatusBadge.vue'
export { default as FederationStatusPanel } from './components/FederationStatusPanel.vue'
export { default as PhaseSwitchPanel } from './components/PhaseSwitchPanel.vue'
export { default as SettingsDiagnosePanel } from './components/SettingsDiagnosePanel.vue'
export { default as PlannerSourceBadge } from './components/PlannerSourceBadge.vue'
export { default as PlannerReasoning } from './components/PlannerReasoning.vue'
export { default as MetaCognitionPanel } from './components/MetaCognitionPanel.vue'
export { default as RemoteEngineTag } from './components/RemoteEngineTag.vue'
export { default as ConditionLabel } from './components/ConditionLabel.vue'
export { default as SupervisorStream } from './components/SupervisorStream.vue'
export { default as PlanCompilerPanel } from './components/PlanCompilerPanel.vue'
export { default as SelfReflectionBanner } from './components/SelfReflectionBanner.vue'
export { default as CapabilityMatchBadge } from './components/CapabilityMatchBadge.vue'
export { default as PlanTreeView } from './components/PlanTreeView.vue'

export { installErrorHandler } from './errorHandler'
export {
  i18n,
  installI18n,
  setLocale,
  getLocale,
  toggleLocale,
  useAppI18n,
  SUPPORTED_LOCALES,
  getElementPlusLocale,
} from './i18n'

export { usePlannerInfo } from './composables/usePlannerInfo'
export { useMetaCognitionEvents } from './composables/useMetaCognitionEvents'
export { useDynamicNodeState } from './composables/useDynamicNodeState'
export * from './composables/useSupervisorSSE'

export * from './types/supervisor'