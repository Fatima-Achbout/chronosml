{{/* Namespace: values.namespace, else the release namespace. */}}
{{- define "chronosml-obs.namespace" -}}
{{- default .Release.Namespace .Values.namespace -}}
{{- end -}}

{{/* Selector labels. Call with (dict "root" . "name" "grafana"). */}}
{{- define "chronosml-obs.selectorLabels" -}}
app: {{ .name }}
app.kubernetes.io/name: {{ .name }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
{{- end -}}

{{- define "chronosml-obs.labels" -}}
{{ include "chronosml-obs.selectorLabels" . }}
app.kubernetes.io/component: {{ .name }}
app.kubernetes.io/part-of: chronosml
app.kubernetes.io/managed-by: {{ .root.Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .root.Chart.Name .root.Chart.Version | replace "+" "_" | quote }}
{{- end -}}

{{/* Fails when an image is unpinned or uses :latest (CONTRACT section 8 rule 7). */}}
{{- define "chronosml-obs.image" -}}
{{- $image := . -}}
{{- if or (not (contains ":" $image)) (hasSuffix ":latest" (lower $image)) -}}
{{- fail (printf "image %q must be pinned with a tag other than 'latest' (CONTRACT section 8 rule 7)" $image) -}}
{{- end -}}
{{- $image -}}
{{- end -}}

{{/* Restricted container security context. Call with (dict "uid" 10001 "gid" 10001). */}}
{{- define "chronosml-obs.containerSecurityContext" -}}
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
