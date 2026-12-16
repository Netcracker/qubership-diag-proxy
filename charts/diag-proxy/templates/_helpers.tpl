{{/* Old releases upgraded with --reuse-values may have no gateway settings. */}}
{{- define "diag-proxy.settings" -}}
{{- $v := .Values -}}
{{- $g := $v.gateway | default dict -}}
{{- if and $g.image (not (kindIs "string" $g.image)) -}}
{{- fail "Set gateway.image to a full OTEC image reference" -}}
{{- end -}}
{{- $tcp := ($g.tcp | default dict).mode | default "passthrough" -}}
{{- $dumps := ($g.dumps | default dict).mode | default "passthrough" -}}
{{- $traces := merge (dict) ($g.traces | default dict) (dict "otlp" "passthrough" "jaeger" "passthrough" "zipkin" "passthrough") -}}
{{/* Helm parses unquoted values such as 0 and false as non-string scalars. */}}
{{- $repository := ternary (toString $v.IMAGE_REPOSITORY) "" (ne $v.IMAGE_REPOSITORY nil) -}}
{{- $tag := ternary (toString $v.TAG) "" (ne $v.TAG nil) -}}
{{- $nginxImage := "" -}}
{{- if and $repository $tag -}}
{{- $nginxImage = printf "%s:%s" $repository $tag -}}
{{- end -}}
{{- $legacy := or (and $nginxImage (not $g.image)) ($v.tlsConfig | default dict).enabled $v.ZIPKIN_COLLECTOR_HOST $v.ZIPKIN_COLLECTOR_PORT
    $v.JAEGER_AGENT_PORT $v.JAEGER_GRPC_PORT $v.JAEGER_THRIFT_PORT -}}
{{- $modes := list $tcp $dumps $traces.otlp $traces.jaeger $traces.zipkin -}}
{{- range $mode := $modes -}}
{{- if not (has $mode (list "passthrough" "discard")) -}}
{{- fail "Gateway modes must be passthrough or discard" -}}
{{- end -}}
{{- end -}}
{{- if and $legacy (or $g.rules (has "discard" $modes)) -}}
{{- fail "Gateway rules and discard require OTEC. Check the nginx image override, profiler TLS, and legacy Jaeger and Zipkin destinations" -}}
{{- end -}}
{{- $tcpHost := $v.ESC_COLLECTOR_HOST -}}
{{- $dumpsHost := $v.ESC_STATIC_HOST -}}
{{- $jaeger := $v.JAEGER_COLLECTOR_HOST -}}
{{- $escNamespace := ternary (toString $v.ESC_COLLECTOR_NS) "" (ne $v.ESC_COLLECTOR_NS nil) -}}
{{- if $escNamespace -}}
{{- $tcpHost = default (printf "esc-collector-service.%s.svc" $escNamespace) $tcpHost -}}
{{- $dumpsHost = default (printf "esc-static-service.%s.svc" $escNamespace) $dumpsHost -}}
{{- end -}}
{{- $jaegerNamespace := ternary (toString $v.JAEGER_NS) "" (ne $v.JAEGER_NS nil) -}}
{{- if $jaegerNamespace -}}
{{- $jaeger = default (printf "jaeger-collector.%s.svc" $jaegerNamespace) $jaeger -}}
{{- end -}}
otec: {{ not $legacy }}
{{- if $legacy }}
image: {{ default "ghcr.io/netcracker/diag-proxy:main" $nginxImage | quote }}
{{- else }}
image: {{ default "ghcr.io/netcracker/qubership-open-telemetry-collector@sha256:9d118e6d3c30870f00403dc02054a68739d74bdaa1f8f288c264791aaad86866" $g.image | quote }}
{{- end }}
tcpHost: {{ $tcpHost | default "" | quote }}
dumpsHost: {{ $dumpsHost | default "" | quote }}
jaeger: {{ $jaeger | default "" | quote }}
tcp: {{ or (not (empty $tcpHost)) (eq $tcp "discard") }}
dumps: {{ or (not (empty $dumpsHost)) (eq $dumps "discard") }}
tcpMode: {{ $tcp }}
dumpsMode: {{ $dumps }}
traces: {{ $traces | toJson }}
{{- range $name := list "otlp" "jaeger" "zipkin" }}
{{ $name }}Enabled: {{ or (not (empty $jaeger)) (eq (index $traces $name) "discard") }}
{{- end }}
{{- end -}}
