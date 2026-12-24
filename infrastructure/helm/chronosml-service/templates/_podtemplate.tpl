{{/* Pod template body (metadata + spec), shared by the Deployment and the Rollout so both stay identical. */}}
{{- define "chronosml-service.podTemplate" -}}
{{- $port := include "chronosml-service.port" . -}}
metadata:
  labels:
    {{- include "chronosml-service.labels" . | nindent 4 }}
  annotations:
    checksum/config: {{ include (print .Template.BasePath "/configmap.yaml") . | sha256sum }}
    {{- if .Values.metrics.scrape }}
    prometheus.io/scrape: "true"
    prometheus.io/port: {{ $port | quote }}
    prometheus.io/path: {{ .Values.metrics.path | quote }}
    {{- end }}
    {{- with .Values.podAnnotations }}
    {{- toYaml . | nindent 4 }}
    {{- end }}
spec:
  serviceAccountName: {{ include "chronosml-service.serviceAccountName" . }}
  automountServiceAccountToken: false
  {{- with .Values.imagePullSecrets }}
  imagePullSecrets:
    {{- toYaml . | nindent 4 }}
  {{- end }}
  securityContext:
    {{- toYaml .Values.podSecurityContext | nindent 4 }}
  {{- if .Values.datasetInit.enabled }}
  {{- $d := .Values.datasetInit }}
  # Copies the dataset from MinIO to a pod volume before the service starts. It fails, and Kubernetes
  # retries it, until the object exists (infrastructure/scripts/upload-dataset.ps1).
  initContainers:
    - name: fetch-dataset
      image: {{ required "datasetInit.image is required" $d.image | quote }}
      command: ["/bin/sh", "-c"]
      args:
        - |
          set -e
          mc alias set src "$MINIO_ENDPOINT" "$AWS_ACCESS_KEY_ID" "$AWS_SECRET_ACCESS_KEY" >/dev/null
          mc cp --quiet "src/$DATASET_OBJECT" "$DATASET_PATH"
          test -s "$DATASET_PATH"
      env:
        - name: MC_CONFIG_DIR
          value: /tmp/.mc
        - name: MINIO_ENDPOINT
          value: {{ required "datasetInit.endpointUrl is required" $d.endpointUrl | quote }}
        - name: DATASET_OBJECT
          value: {{ required "datasetInit.object is required" $d.object | quote }}
        - name: DATASET_PATH
          value: {{ required "env.DATASET_PATH is required with datasetInit" .Values.env.DATASET_PATH | quote }}
        {{- range list "AWS_ACCESS_KEY_ID" "AWS_SECRET_ACCESS_KEY" }}
        - name: {{ . }}
          valueFrom:
            secretKeyRef:
              name: {{ $d.existingSecret }}
              key: {{ . }}
        {{- end }}
      resources:
        {{- toYaml $d.resources | nindent 8 }}
      securityContext:
        {{- toYaml .Values.securityContext | nindent 8 }}
      volumeMounts:
        - name: tmp
          mountPath: /tmp
        - name: dataset
          mountPath: {{ dir .Values.env.DATASET_PATH }}
  {{- end }}
  containers:
    - name: {{ include "chronosml-service.name" . }}
      image: {{ include "chronosml-service.image" . | quote }}
      imagePullPolicy: {{ .Values.image.pullPolicy }}
      ports:
        - name: http
          containerPort: {{ $port }}
          protocol: TCP
      envFrom:
        - configMapRef:
            name: {{ include "chronosml-service.name" . }}
        {{- range .Values.envFromSecrets }}
        - secretRef:
            name: {{ . | quote }}
        {{- end }}
      # Kubernetes removes the pod from the Service while it stops it. Without this pause, requests
      # still sent to the pod are refused (seen in the run SC2-20261224-03).
      lifecycle:
        preStop:
          exec:
            command: ["sleep", "{{ .Values.preStopSleepSeconds }}"]
      livenessProbe:
        httpGet:
          path: {{ .Values.probes.liveness.path }}
          port: {{ $port }}
        initialDelaySeconds: {{ .Values.probes.liveness.initialDelaySeconds }}
        periodSeconds: {{ .Values.probes.liveness.periodSeconds }}
        timeoutSeconds: {{ .Values.probes.liveness.timeoutSeconds }}
        failureThreshold: {{ .Values.probes.liveness.failureThreshold }}
      readinessProbe:
        httpGet:
          path: {{ .Values.probes.readiness.path }}
          port: {{ $port }}
        initialDelaySeconds: {{ .Values.probes.readiness.initialDelaySeconds }}
        periodSeconds: {{ .Values.probes.readiness.periodSeconds }}
        timeoutSeconds: {{ .Values.probes.readiness.timeoutSeconds }}
        failureThreshold: {{ .Values.probes.readiness.failureThreshold }}
      resources:
        {{- toYaml (required "resources (requests and limits) are required (CONTRACT section 8 rule 5)" .Values.resources) | nindent 8 }}
      securityContext:
        {{- toYaml .Values.securityContext | nindent 8 }}
      volumeMounts:
        - name: tmp
          mountPath: /tmp
        {{- if .Values.datasetInit.enabled }}
        - name: dataset
          mountPath: {{ dir .Values.env.DATASET_PATH }}
          readOnly: true
        {{- end }}
        {{- with .Values.extraVolumeMounts }}
        {{- toYaml . | nindent 8 }}
        {{- end }}
  volumes:
    - name: tmp
      emptyDir:
        sizeLimit: {{ .Values.tmpVolume.sizeLimit }}
    {{- if .Values.datasetInit.enabled }}
    - name: dataset
      emptyDir:
        sizeLimit: {{ .Values.datasetInit.sizeLimit }}
    {{- end }}
    {{- with .Values.extraVolumes }}
    {{- toYaml . | nindent 4 }}
    {{- end }}
  {{- with .Values.nodeSelector }}
  nodeSelector:
    {{- toYaml . | nindent 4 }}
  {{- end }}
  {{- with .Values.affinity }}
  affinity:
    {{- toYaml . | nindent 4 }}
  {{- end }}
  {{- with .Values.tolerations }}
  tolerations:
    {{- toYaml . | nindent 4 }}
  {{- end }}
{{- end -}}
