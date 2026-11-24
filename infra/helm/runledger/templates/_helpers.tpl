{{/*
Expand the name of the chart.
*/}}
{{- define "runledger.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create a default fully qualified app name.
*/}}
{{- define "runledger.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Chart label.
*/}}
{{- define "runledger.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Common labels applied to all resources.
*/}}
{{- define "runledger.labels" -}}
helm.sh/chart: {{ include "runledger.chart" . }}
{{ include "runledger.selectorLabels" . }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Selector labels (used in matchLabels + podSelector).
*/}}
{{- define "runledger.selectorLabels" -}}
app.kubernetes.io/name: {{ include "runledger.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
ServiceAccount name.
*/}}
{{- define "runledger.serviceAccountName" -}}
{{- if .Values.serviceAccount.create }}
{{- default (include "runledger.fullname" .) .Values.serviceAccount.name }}
{{- else }}
{{- default "default" .Values.serviceAccount.name }}
{{- end }}
{{- end }}

{{/*
Database URL — existing secret, in-cluster Postgres, or external value.
*/}}
{{- define "runledger.databaseUrl" -}}
{{- if .Values.secrets.existingSecret -}}
valueFrom:
  secretKeyRef:
    name: {{ .Values.secrets.existingSecret }}
    key: DATABASE_URL
{{- else if .Values.postgres.inCluster -}}
value: {{ printf "postgresql+asyncpg://%s:%s@%s-postgres:%v/%s" .Values.postgres.user .Values.postgres.password (include "runledger.fullname" .) .Values.postgres.port .Values.postgres.database | quote }}
{{- else -}}
value: {{ required "externalDatabase.url is required (or set postgres.inCluster=true)" .Values.externalDatabase.url | quote }}
{{- end }}
{{- end }}

{{/*
Redis URL — existing secret, in-cluster Redis, or external value.
*/}}
{{- define "runledger.redisUrl" -}}
{{- if .Values.secrets.existingSecret -}}
valueFrom:
  secretKeyRef:
    name: {{ .Values.secrets.existingSecret }}
    key: REDIS_URL
{{- else if .Values.redis.inCluster -}}
value: {{ printf "redis://:%s@%s-redis:%v/0" (required "redis.password is required when redis.inCluster=true" .Values.redis.password) (include "runledger.fullname" .) .Values.redis.port | quote }}
{{- else -}}
value: {{ required "externalRedis.url is required (or set redis.inCluster=true)" .Values.externalRedis.url | quote }}
{{- end }}
{{- end }}

{{/*
Store URLs — in-cluster service DNS unless the store is marked external.
*/}}
{{- define "runledger.qdrantUrl" -}}
{{- if .Values.stores.qdrant.external -}}{{ required "stores.qdrant.url required when external" .Values.stores.qdrant.url }}{{- else -}}http://{{ include "runledger.fullname" . }}-qdrant:{{ .Values.stores.qdrant.port }}{{- end -}}
{{- end }}
{{- define "runledger.lettaUrl" -}}
{{- if .Values.stores.letta.external -}}{{ required "stores.letta.url required when external" .Values.stores.letta.url }}{{- else -}}http://{{ include "runledger.fullname" . }}-letta:{{ .Values.stores.letta.port }}{{- end -}}
{{- end }}
{{- define "runledger.memoryDbUrl" -}}
{{- if .Values.stores.memoryDb.external -}}{{ required "stores.memoryDb.url required when external" .Values.stores.memoryDb.url }}{{- else -}}postgresql://{{ .Values.stores.memoryDb.user }}:{{ .Values.stores.memoryDb.password }}@{{ include "runledger.fullname" . }}-memory-db:{{ .Values.stores.memoryDb.port }}/{{ .Values.stores.memoryDb.database }}{{- end -}}
{{- end }}

{{/*
Shared optimization-layer env — all inter-service URLs + store URLs + model config.
Included on api/worker/beat and every optimization microservice pod. Over-provisioning
env a given pod doesn't read is harmless; it keeps wiring in one place.
*/}}
{{- define "runledger.optimizationEnv" -}}
{{- $full := include "runledger.fullname" . -}}
- name: EMBEDDING_SVC_URL
  value: {{ printf "http://%s-embedding:8100" $full | quote }}
- name: SEMANTIC_CACHE_SVC_URL
  value: {{ printf "http://%s-semantic-cache:8101" $full | quote }}
- name: RERANKER_SVC_URL
  value: {{ printf "http://%s-reranker:8102" $full | quote }}
- name: CONTEXT_COMPILER_SVC_URL
  value: {{ printf "http://%s-context-compiler:8103" $full | quote }}
- name: COMPRESSION_SVC_URL
  value: {{ printf "http://%s-compression:8104" $full | quote }}
- name: GATEWAY_RS_URL
  value: {{ printf "http://%s-gateway-rs:8210" $full | quote }}
- name: KG_SVC_URL
  value: {{ printf "http://%s-kg:8106" $full | quote }}
- name: MEMORY_SVC_URL
  value: {{ printf "http://%s-memory:8107" $full | quote }}
- name: SKILL_REGISTRY_URL
  value: {{ printf "http://%s-skill-registry:8108" $full | quote }}
- name: FLYWHEEL_SVC_URL
  value: {{ printf "http://%s-flywheel:8109" $full | quote }}
- name: QDRANT_URL
  value: {{ include "runledger.qdrantUrl" . | quote }}
# MCP gateway: resolves each caller's RunLedger API key to its workspace.
- name: RUNLEDGER_CONTROL_PLANE_URL
  value: {{ printf "http://%s-api:%v" $full .Values.service.api.port | quote }}
- name: RUNLEDGER_CONTROL_PLANE_ADMIN_SECRET
  {{- include "runledger.secretRef" (list . "ADMIN_SECRET" .Values.secrets.adminSecret) | nindent 2 }}
# gateway-rs: proxies whose X-Forwarded-For is trusted for IP ACLs (review G-18).
- name: RUNLEDGER_GATEWAY_TRUSTED_PROXIES
  value: {{ .Values.gatewayTrustedProxies | default "" | quote }}
{{ include "runledger.internalServiceTokenEnv" . }}
- name: LETTA_BASE_URL
  value: {{ include "runledger.lettaUrl" . | quote }}
- name: OLLAMA_BASE_URL
  value: {{ .Values.optimization.ollamaBaseUrl | quote }}
- name: VLLM_BASE_URL
  value: {{ .Values.optimization.vllmBaseUrl | quote }}
- name: LOCAL_LLM_MODEL
  value: {{ .Values.optimization.localLlmModel | quote }}
- name: LETTA_MODEL
  value: {{ .Values.optimization.localLlmModel | quote }}
- name: EMBEDDING_MODEL
  value: {{ .Values.optimization.embeddingModel | quote }}
- name: EMBEDDING_DIM
  value: {{ .Values.optimization.embeddingDim | quote }}
- name: RERANKER_MODEL
  value: {{ .Values.optimization.rerankerModel | quote }}
- name: COMPRESSION_MODEL
  value: {{ .Values.optimization.compressionModel | quote }}
{{- end }}

{{/*
Soft/hard pod anti-affinity for a component, spreading replicas across nodes.
Usage: {{ include "runledger.antiAffinity" (list . "embedding") }}
*/}}
{{- define "runledger.antiAffinity" -}}
{{- $ctx := index . 0 -}}
{{- $component := index . 1 -}}
{{- $mode := $ctx.Values.optimization.antiAffinity -}}
{{- if ne $mode "off" }}
affinity:
  podAntiAffinity:
    {{- if eq $mode "hard" }}
    requiredDuringSchedulingIgnoredDuringExecution:
      - topologyKey: kubernetes.io/hostname
        labelSelector:
          matchLabels:
            {{- include "runledger.selectorLabels" $ctx | nindent 12 }}
            app.kubernetes.io/component: {{ $component }}
    {{- else }}
    preferredDuringSchedulingIgnoredDuringExecution:
      - weight: 100
        podAffinityTerm:
          topologyKey: kubernetes.io/hostname
          labelSelector:
            matchLabels:
              {{- include "runledger.selectorLabels" $ctx | nindent 14 }}
              app.kubernetes.io/component: {{ $component }}
    {{- end }}
{{- end }}
{{- end }}

{{/*
Secret key reference helper — returns either secretKeyRef (existing secret) or value.
Usage: {{ include "runledger.secretRef" (list . "SECRET_KEY" .Values.secrets.secretKey) }}
*/}}
{{- define "runledger.secretRef" -}}
{{- $ctx := index . 0 -}}
{{- $key := index . 1 -}}
{{- $val := index . 2 -}}
{{- if $ctx.Values.secrets.existingSecret -}}
valueFrom:
  secretKeyRef:
    name: {{ $ctx.Values.secrets.existingSecret }}
    key: {{ $key }}
    optional: true
{{- else -}}
value: {{ $val | quote }}
{{- end }}
{{- end }}

{{/*
INTERNAL_SERVICE_TOKEN — required by every optimization microservice on non-health
requests and sent by its callers. With an existing secret it reads the
INTERNAL_SERVICE_TOKEN key when internalServiceToken is set, otherwise ADMIN_SECRET.
*/}}
{{- define "runledger.internalServiceTokenEnv" -}}
- name: INTERNAL_SERVICE_TOKEN
{{- if .Values.secrets.existingSecret }}
  valueFrom:
    secretKeyRef:
      name: {{ .Values.secrets.existingSecret }}
      key: {{ ternary "INTERNAL_SERVICE_TOKEN" "ADMIN_SECRET" (ne (default "" .Values.secrets.internalServiceToken) "") }}
{{- else }}
  value: {{ .Values.secrets.internalServiceToken | default .Values.secrets.adminSecret | default .Values.secrets.secretKey | quote }}
{{- end }}
{{- end }}

{{/*
Image tag: the value given, else the chart appVersion. "latest" is refused (review P-13).
Usage: {{ include "runledger.imageTag" (list . .Values.image.tag) }}
*/}}
{{- define "runledger.imageTag" -}}
{{- $ctx := index . 0 -}}
{{- $tag := toString (index . 1 | default $ctx.Chart.AppVersion) -}}
{{- if eq $tag "latest" -}}
{{- fail "Image tag \"latest\" is mutable; pin a release version or sha-<git sha> (review P-13)" -}}
{{- end -}}
{{- $tag -}}
{{- end }}

{{/*
Common environment variables shared by api, worker, and beat.
*/}}
{{- define "runledger.commonEnv" -}}
- name: ENVIRONMENT
  value: {{ .Values.environment | default "production" | quote }}
- name: RUNLEDGER_VERSION
  value: {{ include "runledger.imageTag" (list . .Values.image.tag) | quote }}
- name: DATABASE_URL
  {{- include "runledger.databaseUrl" . | nindent 2 }}
- name: REDIS_URL
  {{- include "runledger.redisUrl" . | nindent 2 }}
{{- if not .Values.secrets.existingSecret }}
{{- $_ := required "secrets.secretKey (or secrets.existingSecret) is required" .Values.secrets.secretKey }}
{{- end }}
- name: SECRET_KEY
  {{- include "runledger.secretRef" (list . "SECRET_KEY" .Values.secrets.secretKey) | nindent 2 }}
- name: ADMIN_SECRET
  {{- include "runledger.secretRef" (list . "ADMIN_SECRET" .Values.secrets.adminSecret) | nindent 2 }}
- name: METRICS_TOKEN
  {{- include "runledger.secretRef" (list . "METRICS_TOKEN" .Values.secrets.metricsToken) | nindent 2 }}
{{ include "runledger.internalServiceTokenEnv" . }}
{{ include "runledger.securityEnv" . }}
- name: KMS_PROVIDER
  value: {{ .Values.secrets.kmsProvider | quote }}
{{- if eq .Values.secrets.kmsProvider "aws_kms" }}
- name: AWS_KMS_KEY_ID
  {{- include "runledger.secretRef" (list . "AWS_KMS_KEY_ID" .Values.secrets.awsKmsKeyId) | nindent 2 }}
- name: AWS_KMS_REGION
  value: {{ .Values.secrets.awsKmsRegion | quote }}
{{- end }}
{{- if eq .Values.secrets.kmsProvider "vault" }}
- name: VAULT_ADDR
  value: {{ .Values.secrets.vaultAddr | quote }}
- name: VAULT_TOKEN
  {{- include "runledger.secretRef" (list . "VAULT_TOKEN" .Values.secrets.vaultToken) | nindent 2 }}
- name: VAULT_TRANSIT_KEY
  value: {{ .Values.secrets.vaultTransitKey | quote }}
{{- end }}
- name: CORS_ORIGINS
  value: {{ .Values.corsOrigins | quote }}
- name: SMTP_HOST
  value: {{ .Values.email.smtpHost | quote }}
- name: SMTP_PORT
  value: {{ .Values.email.smtpPort | quote }}
- name: SMTP_USER
  {{- include "runledger.secretRef" (list . "SMTP_USER" .Values.email.smtpUser) | nindent 2 }}
- name: SMTP_PASSWORD
  {{- include "runledger.secretRef" (list . "SMTP_PASSWORD" .Values.email.smtpPassword) | nindent 2 }}
- name: SMTP_FROM
  value: {{ .Values.email.smtpFrom | quote }}
- name: APP_BASE_URL
  value: {{ .Values.email.appBaseUrl | quote }}
{{- if .Values.optimization.enabled }}
{{ include "runledger.optimizationEnv" . }}
{{- end }}
{{- end }}

{{/*
Wave 1 security settings (W1-A, wired in W2-E): stored-secret encryption keys, the
dedicated internal-channel tokens, log redaction and session lifetimes. In production
the three required secrets must be set (or come from existingSecret).
*/}}
{{- define "runledger.securityEnv" -}}
{{- $s := .Values.secrets -}}
{{- if and (eq (.Values.environment | default "production") "production") $s.requireProductionSecrets (not $s.existingSecret) -}}
{{- $_ := required "secrets.secretsMasterKey is required in production (or use secrets.existingSecret)" $s.secretsMasterKey -}}
{{- $_ := required "secrets.gatewayInternalToken is required in production (or use secrets.existingSecret)" $s.gatewayInternalToken -}}
{{- $_ := required "secrets.mcpInternalToken is required in production (or use secrets.existingSecret)" $s.mcpInternalToken -}}
{{- end -}}
- name: SECRETS_MASTER_KEY
  {{- include "runledger.secretRef" (list . "SECRETS_MASTER_KEY" $s.secretsMasterKey) | nindent 2 }}
- name: SECRETS_KMS_KEY_ID
  {{- include "runledger.secretRef" (list . "SECRETS_KMS_KEY_ID" $s.secretsKmsKeyId) | nindent 2 }}
- name: GATEWAY_INTERNAL_TOKEN
  {{- include "runledger.secretRef" (list . "GATEWAY_INTERNAL_TOKEN" $s.gatewayInternalToken) | nindent 2 }}
- name: MCP_INTERNAL_TOKEN
  {{- include "runledger.secretRef" (list . "MCP_INTERNAL_TOKEN" $s.mcpInternalToken) | nindent 2 }}
- name: LOG_REDACTION
  value: {{ .Values.logRedaction | default "on" | quote }}
- name: SESSION_TTL_DAYS
  value: {{ .Values.auth.sessionTtlDays | default 7 | quote }}
- name: SESSION_ACCESS_TTL_MINUTES
  value: {{ .Values.auth.sessionAccessTtlMinutes | default 15 | quote }}
{{- end }}
