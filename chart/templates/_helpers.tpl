{{- define "imgopt.selector" -}}
app.kubernetes.io/name: imgopt
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}
{{- define "imgopt.version" -}}
{{ .Values.image.tag | default .Chart.AppVersion }}
{{- end }}
{{- define "imgopt.labels" -}}
{{ include "imgopt.selector" . }}
app.kubernetes.io/version: {{ include "imgopt.version" . | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}
