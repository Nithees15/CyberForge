{{/* Name helpers. */}}

{{- define "cyberforge.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "cyberforge.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default .Chart.Name .Values.nameOverride -}}
{{- if contains $name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- define "cyberforge.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
app.kubernetes.io/name: {{ include "cyberforge.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: cyberforge
{{- end -}}

{{- define "cyberforge.selectorLabels" -}}
app.kubernetes.io/name: {{ include "cyberforge.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "cyberforge.serviceAccountName" -}}
{{- if .Values.serviceAccount.create -}}
{{- default (include "cyberforge.fullname" .) .Values.serviceAccount.name -}}
{{- else -}}
{{- default "default" .Values.serviceAccount.name -}}
{{- end -}}
{{- end -}}

{{- define "cyberforge.postgresHost" -}}
{{- if .Values.postgresql.enabled -}}
{{ include "cyberforge.fullname" . }}-postgresql
{{- else -}}
{{ required "external.host is required when postgresql.enabled is false" .Values.external.host }}
{{- end -}}
{{- end -}}

{{- define "cyberforge.secretName" -}}
{{- if .Values.existingSecret -}}
{{ .Values.existingSecret }}
{{- else -}}
{{ include "cyberforge.fullname" . }}
{{- end -}}
{{- end -}}

{{/*
Environment shared by the API and the worker.

Defined once so the two cannot drift apart — a worker configured differently
from the API that enqueued its jobs is a genuinely confusing failure mode.
*/}}
{{- define "cyberforge.env" -}}
- name: CYBERFORGE_ENV
  value: {{ .Values.config.env | quote }}
- name: CYBERFORGE_LOG_LEVEL
  value: {{ .Values.config.logLevel | quote }}
- name: CYBERFORGE_LOG_FORMAT
  value: {{ .Values.config.logFormat | quote }}
- name: CYBERFORGE_SECRET_KEY
  valueFrom:
    secretKeyRef:
      name: {{ include "cyberforge.secretName" . }}
      key: {{ if .Values.existingSecret }}{{ .Values.existingSecretKeyRef }}{{ else }}secret-key{{ end }}
- name: CYBERFORGE_CORS_ORIGINS
  value: {{ .Values.config.corsOrigins | quote }}

- name: POSTGRES_HOST
  value: {{ include "cyberforge.postgresHost" . }}
- name: POSTGRES_PORT
  value: {{ (ternary 5432 .Values.external.port .Values.postgresql.enabled) | quote }}
- name: POSTGRES_DB
  value: {{ (ternary .Values.postgresql.database .Values.external.database .Values.postgresql.enabled) | quote }}
- name: POSTGRES_USER
  value: {{ (ternary .Values.postgresql.username .Values.external.username .Values.postgresql.enabled) | quote }}
- name: POSTGRES_PASSWORD
  valueFrom:
    secretKeyRef:
      name: {{ if .Values.postgresql.enabled }}{{ default (include "cyberforge.secretName" .) .Values.postgresql.existingSecret }}{{ else }}{{ required "external.existingSecret is required when postgresql.enabled is false" .Values.external.existingSecret }}{{ end }}
      key: postgres-password

{{- if .Values.redis.enabled }}
- name: CYBERFORGE_REDIS_URL
  value: redis://{{ include "cyberforge.fullname" . }}-redis:6379/0
{{- end }}
- name: CYBERFORGE_REDIS_OPTIONAL
  value: "true"

- name: CYBERFORGE_STORAGE_BACKEND
  value: {{ .Values.storage.backend | quote }}
{{- if eq .Values.storage.backend "filesystem" }}
- name: CYBERFORGE_STORAGE_LOCAL_PATH
  value: /var/lib/cyberforge/storage
{{- else }}
- name: CYBERFORGE_S3_ENDPOINT
  value: {{ .Values.storage.s3.endpoint | quote }}
- name: CYBERFORGE_S3_BUCKET
  value: {{ .Values.storage.s3.bucket | quote }}
- name: CYBERFORGE_S3_SECURE
  value: {{ .Values.storage.s3.secure | quote }}
- name: CYBERFORGE_S3_ACCESS_KEY
  valueFrom:
    secretKeyRef:
      name: {{ required "storage.s3.existingSecret is required when storage.backend is s3" .Values.storage.s3.existingSecret }}
      key: access-key
- name: CYBERFORGE_S3_SECRET_KEY
  valueFrom:
    secretKeyRef:
      name: {{ .Values.storage.s3.existingSecret }}
      key: secret-key
{{- end }}

- name: CYBERFORGE_DOCKER_ENABLED
  value: {{ .Values.labOrchestration.enabled | quote }}
{{- if and .Values.labOrchestration.enabled (eq .Values.labOrchestration.mode "socket") }}
- name: CYBERFORGE_DOCKER_HOST
  value: unix:///var/run/docker.sock
{{- else if .Values.labOrchestration.enabled }}
- name: CYBERFORGE_DOCKER_HOST
  value: {{ required "labOrchestration.dockerHost is required in tcp mode" .Values.labOrchestration.dockerHost | quote }}
{{- end }}

- name: CYBERFORGE_MFA_ENFORCE_FOR_ADMINS
  value: {{ .Values.config.mfaEnforceForAdmins | quote }}
- name: CYBERFORGE_MFA_REQUIRED_GLOBALLY
  value: {{ .Values.config.mfaRequiredGlobally | quote }}
- name: CYBERFORGE_SSO_ENABLED
  value: {{ .Values.config.ssoEnabled | quote }}
{{- if .Values.config.ssoRedirectBaseUrl }}
- name: CYBERFORGE_SSO_REDIRECT_BASE_URL
  value: {{ .Values.config.ssoRedirectBaseUrl | quote }}
{{- end }}

- name: CYBERFORGE_JOBS_ENABLED
  value: {{ .Values.config.jobsEnabled | quote }}
- name: CYBERFORGE_WEBHOOKS_ENABLED
  value: {{ .Values.config.webhooksEnabled | quote }}
- name: CYBERFORGE_IMAGE_SCANNING_ENABLED
  value: {{ .Values.config.imageScanningEnabled | quote }}
- name: CYBERFORGE_IMAGE_SCAN_BLOCK_SEVERITY
  value: {{ .Values.config.imageScanBlockSeverity | quote }}

- name: CYBERFORGE_QUOTA_MAX_LABS_PER_USER
  value: {{ .Values.config.quotaMaxLabsPerUser | quote }}
- name: CYBERFORGE_QUOTA_MAX_RUNNING_LABS_PER_USER
  value: {{ .Values.config.quotaMaxRunningLabsPerUser | quote }}
- name: CYBERFORGE_QUOTA_MAX_MEMORY_MB_PER_USER
  value: {{ .Values.config.quotaMaxMemoryMbPerUser | quote }}

- name: CYBERFORGE_TRACING_ENABLED
  value: {{ .Values.config.tracingEnabled | quote }}
{{- if .Values.config.otlpEndpoint }}
- name: CYBERFORGE_OTLP_ENDPOINT
  value: {{ .Values.config.otlpEndpoint | quote }}
{{- end }}
- name: CYBERFORGE_METRICS_ENABLED
  value: {{ .Values.config.metricsEnabled | quote }}
- name: CYBERFORGE_DOCS_ENABLED
  value: {{ .Values.config.docsEnabled | quote }}
{{- end -}}

{{/*
Writable mounts.

The root filesystem is read-only, so anything that writes at runtime needs an
explicit volume — otherwise the first temp file kills the pod.
*/}}
{{- define "cyberforge.writableVolumeMounts" -}}
- name: tmp
  mountPath: /tmp
{{- if eq .Values.storage.backend "filesystem" }}
- name: storage
  mountPath: /var/lib/cyberforge/storage
{{- end }}
{{- end -}}

{{- define "cyberforge.writableVolumes" -}}
- name: tmp
  emptyDir: {}
{{- if eq .Values.storage.backend "filesystem" }}
- name: storage
  persistentVolumeClaim:
    claimName: {{ include "cyberforge.fullname" . }}-storage
{{- end }}
{{- end -}}
