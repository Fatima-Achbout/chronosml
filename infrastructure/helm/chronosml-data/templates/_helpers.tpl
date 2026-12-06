{{/* Namespace: values.namespace, else the release namespace. */}}
{{- define "chronosml-data.namespace" -}}
{{- default .Release.Namespace .Values.namespace -}}
{{- end -}}

{{/* Selector labels. Call with (dict "root" . "name" "redpanda"). */}}
{{- define "chronosml-data.selectorLabels" -}}
app: {{ .name }}
app.kubernetes.io/name: {{ .name }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
{{- end -}}

{{- define "chronosml-data.labels" -}}
{{ include "chronosml-data.selectorLabels" . }}
app.kubernetes.io/component: {{ .name }}
app.kubernetes.io/part-of: chronosml
app.kubernetes.io/managed-by: {{ .root.Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .root.Chart.Name .root.Chart.Version | replace "+" "_" | quote }}
{{- end -}}

{{/* Fails when an image is unpinned or uses :latest (CONTRACT section 8 rule 7). */}}
{{- define "chronosml-data.image" -}}
{{- $image := . -}}
{{- if or (not (contains ":" $image)) (hasSuffix ":latest" (lower $image)) -}}
{{- fail (printf "image %q must be pinned with a tag other than 'latest' (CONTRACT section 8 rule 7)" $image) -}}
{{- end -}}
{{- $image -}}
{{- end -}}
