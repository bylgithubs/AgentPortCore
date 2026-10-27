{{- define "agentportcore.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "agentportcore.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- printf "%s" $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}

{{- define "agentportcore.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "agentportcore.labels" -}}
helm.sh/chart: {{ include "agentportcore.chart" . }}
{{ include "agentportcore.selectorLabels" . }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{- define "agentportcore.selectorLabels" -}}
app.kubernetes.io/name: {{ include "agentportcore.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "agentportcore.apiLabels" -}}
helm.sh/chart: {{ include "agentportcore.chart" . }}
app.kubernetes.io/name: {{ include "agentportcore.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/component: api
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{- define "agentportcore.workerLabels" -}}
helm.sh/chart: {{ include "agentportcore.chart" . }}
app.kubernetes.io/name: {{ include "agentportcore.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/component: worker
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{- define "agentportcore.env" -}}
{{- if .Values.database.secretRef }}
- name: DATABASE_PASSWORD
  valueFrom:
    secretKeyRef:
      name: {{ .Values.database.secretRef }}
      key: password
- name: DATABASE_USERNAME
  valueFrom:
    secretKeyRef:
      name: {{ .Values.database.secretRef }}
      key: username
{{- else }}
- name: DATABASE_PASSWORD
  value: {{ .Values.database.password | quote }}
- name: DATABASE_USERNAME
  value: {{ .Values.database.username | quote }}
{{- end }}
- name: DATABASE_HOST
  value: {{ .Values.database.host | quote }}
- name: DATABASE_PORT
  value: {{ .Values.database.port | quote }}
- name: DATABASE_NAME
  value: {{ .Values.database.database | quote }}
- name: AGENTPORTCORE_DB_URL
  value: "postgresql+asyncpg://$(DATABASE_USERNAME):$(DATABASE_PASSWORD)@{{ .Values.database.host }}:{{ .Values.database.port }}/{{ .Values.database.database }}"
- name: APP_HOST
  value: {{ .Values.app.host | quote }}
- name: PROCESS_ROLE
  value: {{ .Values.app.processRole | quote }}
- name: SCHEDULER_MODE
  value: {{ .Values.app.schedulerMode | quote }}
- name: DISTRIBUTED_BACKEND
  value: {{ .Values.app.distributedBackend | quote }}
- name: CHECKPOINT_STORE
  value: {{ .Values.checkpoint.store | quote }}
- name: CHECKPOINT_MODE
  value: {{ .Values.checkpoint.mode | quote }}
- name: MCP_ENABLED
  value: {{ .Values.mcp.enabled | quote }}
- name: A2A_ENABLED
  value: {{ .Values.a2a.enabled | quote }}
- name: OBSERVABILITY_METRICS
  value: {{ .Values.observability.metrics | quote }}
{{- if .Values.federation.enabled }}
- name: FEDERATION_ENABLED
  value: "true"
- name: FEDERATION_DELEGATION_ENABLED
  value: {{ .Values.federation.delegationEnabled | quote }}
{{- end }}
{{- if .Values.observability.otel.exporter }}
- name: OTEL_EXPORTER
  value: {{ .Values.observability.otel.exporter | quote }}
{{- if eq .Values.observability.otel.exporter "otlp" }}
- name: OTEL_ENABLED
  value: "true"
- name: OTEL_EXPORTER_OTLP_ENDPOINT
  value: "http://{{ .Release.Name }}-otel-collector:4317"
- name: OTEL_SERVICE_NAME
  value: {{ printf "%s-api" .Release.Name | quote }}
{{- end }}
{{- end }}
{{- if .Values.observability.langfuse.enabled }}
- name: LANGFUSE_PUBLIC_KEY
  valueFrom:
    secretKeyRef:
      name: langfuse-credentials
      key: publicKey
- name: LANGFUSE_SECRET_KEY
  valueFrom:
    secretKeyRef:
      name: langfuse-credentials
      key: secretKey
- name: LANGFUSE_BASE_URL
  value: {{ .Values.observability.langfuse.baseUrl | quote }}
{{- end }}
{{- with .Values.env }}
{{- toYaml . | nindent 0 }}
{{- end }}
{{- end }}

{{- define "agentportcore.healthProbe" -}}
httpGet:
  path: {{ .Values.probes.liveness.path }}
  port: http
initialDelaySeconds: {{ .Values.probes.liveness.initialDelaySeconds }}
periodSeconds: {{ .Values.probes.liveness.periodSeconds }}
timeoutSeconds: {{ .Values.probes.liveness.timeoutSeconds }}
failureThreshold: {{ .Values.probes.liveness.failureThreshold }}
{{- end }}

{{- define "agentportcore.readinessProbe" -}}
httpGet:
  path: {{ .Values.probes.readiness.path }}
  port: http
initialDelaySeconds: {{ .Values.probes.readiness.initialDelaySeconds }}
periodSeconds: {{ .Values.probes.readiness.periodSeconds }}
timeoutSeconds: {{ .Values.probes.readiness.timeoutSeconds }}
failureThreshold: {{ .Values.probes.readiness.failureThreshold }}
{{- end }}