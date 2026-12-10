{{- define "kfb.name" -}}{{ .Release.Name }}-keepfold-business{{- end -}}
{{- define "kfb.labels" -}}
app.kubernetes.io/name: keepfold-business
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end -}}
{{- define "kfb.selector" -}}
app.kubernetes.io/name: keepfold-business
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}
{{- define "kfb.image" -}}{{ .Values.image.repository }}:{{ .Values.image.tag }}{{- end -}}
