{{/* Namespace: values.namespace, else the release namespace. */}}
{{- define "chronosml-mlops.namespace" -}}
{{- default .Release.Namespace .Values.namespace -}}
{{- end -}}

{{/* Selector labels. Call with (dict "root" . "name" "mlflow"). */}}
{{- define "chronosml-mlops.selectorLabels" -}}
app: {{ .name }}
app.kubernetes.io/name: {{ .name }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
{{- end -}}

{{- define "chronosml-mlops.labels" -}}
{{ include "chronosml-mlops.selectorLabels" . }}
app.kubernetes.io/component: {{ .name }}
app.kubernetes.io/part-of: chronosml
app.kubernetes.io/managed-by: {{ .root.Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .root.Chart.Name .root.Chart.Version | replace "+" "_" | quote }}
{{- end -}}

{{/* Fails when an image is unpinned or uses :latest (CONTRACT section 8 rule 7). */}}
{{- define "chronosml-mlops.image" -}}
{{- $image := . -}}
{{- if or (not (contains ":" $image)) (hasSuffix ":latest" (lower $image)) -}}
{{- fail (printf "image %q must be pinned with a tag other than 'latest' (CONTRACT section 8 rule 7)" $image) -}}
{{- end -}}
{{- $image -}}
{{- end -}}

{{/* MLflow image from repository + tag. The tag is required (the CI deploy job writes the Git short SHA). */}}
{{- define "chronosml-mlops.mlflowImage" -}}
{{- $tag := toString (required "mlflow.image.tag is required: the CI deploy job writes the Git short SHA" .Values.mlflow.image.tag) -}}
{{- include "chronosml-mlops.image" (printf "%s:%s" (required "mlflow.image.repository is required" .Values.mlflow.image.repository) $tag) -}}
{{- end -}}

{{/* Restricted container security context. Call with (dict "uid" 10001 "gid" 10001). */}}
{{- define "chronosml-mlops.containerSecurityContext" -}}
runAsNonRoot: true
runAsUser: {{ .uid }}
runAsGroup: {{ .gid }}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: ["ALL"]
seccompProfile:
  type: RuntimeDefault
{{- end -}}

{{/* PostgreSQL connection variables (CONTRACT section 3). Credentials only from the existing Secret. */}}
{{- define "chronosml-mlops.postgresEnv" -}}
- name: POSTGRES_USER
  valueFrom:
    secretKeyRef:
      name: {{ .Values.postgres.existingSecret }}
      key: POSTGRES_USER
- name: POSTGRES_PASSWORD
  valueFrom:
    secretKeyRef:
      name: {{ .Values.postgres.existingSecret }}
      key: POSTGRES_PASSWORD
- name: POSTGRES_HOST
  value: {{ .Values.postgres.host | quote }}
- name: POSTGRES_PORT
  value: {{ .Values.postgres.port | toString | quote }}
{{- end -}}
