{{/* Service name (CONTRACT section 1). Also the Service, Deployment and ServiceAccount name. */}}
{{- define "chronosml-service.name" -}}
{{- required "name is required (CONTRACT section 1 service name)" .Values.name | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{/* Contract port. */}}
{{- define "chronosml-service.port" -}}
{{- $port := int (required "port is required (CONTRACT section 1 port)" .Values.port) -}}
{{- if lt $port 1 -}}
{{- fail "port must be a positive integer (CONTRACT section 1 port)" -}}
{{- end -}}
{{- $port -}}
{{- end -}}

{{/* Image reference. Fails when the tag is empty or "latest" (CONTRACT section 8 rule 7). */}}
{{- define "chronosml-service.image" -}}
{{- $tag := toString (required "image.tag is required: the CI deploy job writes the Git short SHA" .Values.image.tag) -}}
{{- if eq (lower $tag) "latest" -}}
{{- fail "image.tag must not be 'latest': use the Git short SHA or a semantic version (CONTRACT section 8 rule 7)" -}}
{{- end -}}
{{- $repo := default (printf "ghcr.io/CHANGE_ME_OWNER/chronosml-%s" (include "chronosml-service.name" .)) .Values.image.repository -}}
{{- printf "%s:%s" $repo $tag -}}
{{- end -}}

{{- define "chronosml-service.serviceAccountName" -}}
{{- default (include "chronosml-service.name" .) .Values.serviceAccount.name -}}
{{- end -}}

{{- define "chronosml-service.selectorLabels" -}}
app: {{ include "chronosml-service.name" . }}
app.kubernetes.io/name: {{ include "chronosml-service.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "chronosml-service.labels" -}}
{{ include "chronosml-service.selectorLabels" . }}
app.kubernetes.io/version: {{ .Values.image.tag | toString | quote }}
app.kubernetes.io/component: {{ include "chronosml-service.name" . }}
app.kubernetes.io/part-of: chronosml
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | quote }}
{{- end -}}
