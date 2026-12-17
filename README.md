# Diag proxy

* [Diag proxy](#diag-proxy)
  * [Overview](#overview)
  * [OpenTelemetry Collector gateway](#opentelemetry-collector-gateway)
  * [Logging](#logging)
  * [Before you begin](#before-you-begin)
  * [Deploy in application namespace](#deploy-in-application-namespace)
  * [Deploy](#deploy)
    * [Deploy parameters](#deploy-parameters)
    * [Parameter order and override](#parameter-order-and-override)
  * [Examples](#examples)

## Overview

Diag proxy gives applications a single Service for profiler data, dumps, and traces. The Helm chart runs
the Qubership OpenTelemetry Collector (OTEC) by default. It keeps nginx for configurations that need legacy routing.

## OpenTelemetry Collector gateway

Keep the existing release name, namespace, and `SERVICE_NAME` when you upgrade. The chart preserves the Service
and uses the existing ESC and Jaeger hosts, namespaces, and ports to configure the Collector.

* An explicit host takes precedence over the namespace. To disable an input, clear both its host and namespace
  and set its mode to `passthrough`. In `discard` mode, the input still accepts traffic without a destination.
  The TCP and dump inputs can run independently. For a profiler-only deployment, clear `JAEGER_NS` and
  `JAEGER_COLLECTOR_HOST` and set `gateway.traces.otlp`, `gateway.traces.jaeger`, and `gateway.traces.zipkin`
  to `passthrough`.
* OTLP gRPC and HTTP use `JAEGER_OTEL_GRPC_PORT` and `JAEGER_OTEL_HTTP_PORT`, respectively. The destination must
  accept OTLP. Jaeger gRPC, Jaeger Thrift HTTP, and Zipkin input all use the OTLP gRPC destination.
* The Collector accepts plaintext connections. It processes OTLP traces, metrics, and logs. It has no TChannel
  listener on port 14267. For dumps, it accepts uploads under `/diagnostic` and forwards GET and HEAD requests
  under `/api/v1/`, `/cdt/v2/`, and `/esc/`. The readiness endpoint is `/probes/ready` on port 8888.
* Set `gateway.tcp.mode`, `gateway.dumps.mode`, `gateway.traces.otlp`, `gateway.traces.jaeger`, or
  `gateway.traces.zipkin` to `discard` to accept and drop that traffic. Each defaults to `passthrough`.
  Discarding OTLP traces leaves metrics and logs enabled when a destination exists.
* Set `gateway.rules` to a list of
  [routing rules](https://github.com/Netcracker/qubership-profiler-agent/blob/a6f1be92a4c0/apps/gateway/README.md).
  The extensions reload the mounted rules file without a pod restart.

The chart keeps nginx for profiler TLS (`tlsConfig.enabled`), a separate Zipkin host or port, or an explicit
`JAEGER_AGENT_PORT`, `JAEGER_GRPC_PORT`, or `JAEGER_THRIFT_PORT`. These settings take precedence over `gateway.image`.
The original TLS secret and client certificate settings still apply. The chart rejects rules and discard modes
when nginx handles traffic.

An existing `IMAGE_REPOSITORY` and `TAG` pair pins nginx. Remove both overrides to use the default OTEC build or
set `gateway.image` to a full OTEC image reference, including its tag or digest. Keep the nginx image override
if your clients require encrypted OTLP passthrough, TChannel, or other HTTP paths.

OTEC resolves hostnames when it connects. `SKIP_HOSTNAME_RESOLVING` applies only to nginx.

To switch back to nginx, keep the current chart, clear `gateway.image` and `gateway.rules`, reset the modes to
`passthrough`, and set the previous `IMAGE_REPOSITORY` and `TAG`. Rolling back to chart 0.1.0 can leave the Service
without endpoints because that version omits the pod label the Service selects.

## Logging

Nginx writes startup messages and HTTP access records as JSON, one record per line. Warnings and errors go to
stderr. Other startup records and HTTP access records go to stdout.
HTTP records include `time`, `level`, `message`, `uri`,
`status`, timing, and upstream fields. `request_id` is present only when the request includes `X-Request-Id`.
The access log omits query parameters, authorization headers, cookies, and request bodies. Health probes are not logged.

Nginx error diagnostics remain text on stderr because nginx does not support a JSON error-log format.
Route these records separately from JSON logs. Error diagnostics can contain the original request URI, including query
parameters; keep credentials out of request URLs. TCP forwarding does not produce access records.

`Cannot resolve domain name` means startup could not resolve the configured collector host. Check the `host` field,
the corresponding `*_HOST` or `*_NS` setting, and DNS availability in the pod.

Build an image and run the container checks with Docker, Python 3, and OpenSSL installed:

```bash
docker build -t diag-proxy:test .
./tools/verify-nginx.sh diag-proxy:test
```

## Before you begin

* You need namespace in Kubernetes 1.15+ in which CDT will be installed
* Diag proxy strongly recommended installing it in the application's namespace before deploying application

## Deploy in application namespace

If you want to use diag-proxy to proxy diagnostic data in the application's namespace you must deploy
the agent before deploying the application in this namespace.

To bypass diag-proxy, configure the application to send diagnostic data directly to the collector service.

## Deploy

### Deploy parameters

<!-- markdownlint-disable line-length -->
| Name                          | Default value                               | Description                                                                                                                                                                               |
| ----------------------------- | ------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ESC_COLLECTOR_NS`            | `cdt`                                       | Namespace where Execution Statistics Collector is installed. If neither `ESC_COLLECTOR_NS` nor (`ESC_COLLECTOR_HOST` and `ESC_STATIC_HOST`) are specified, the ESC proxy will be disabled |
| `ESC_COLLECTOR_HOST`          | `esc-collector-service.${ESC_COLLECTOR_NS}` | Collector service of Execution Statistics Collector                                                                                                                                       |
| `ESC_COLLECTOR_PORT`          | `1715`                                      | ESC port which ESC agent use to send collected calls to ESC in special protocol (over TCP)                                                                                                |
| `ESC_STATIC_HOST`             | `esc-static-service.${ESC_COLLECTOR_NS}`    | Static Nginx service of Execution Statistics Collector                                                                                                                                    |
| `ESC_STATIC_PORT`             | `8080`                                      | ESC port which can be use to request new versions of ESC agent and send collected Heap, Thread dumps or top and GC logs (over HTTP)                                                       |
| `ZIPKIN_COLLECTOR_HOST`       | `-`                                         | Host (without port) where Zipkin is installed. Standard `9411` is proxy                                                                                                                   |
| `ZIPKIN_COLLECTOR_PORT`       | `9411`                                      | Zipkin (or Jaeger) port to receive traces in Zipkin format                                                                                                                                |
| `JAEGER_NS`                   | `jaeger`                                    | Namespace where Jaeger is installed. If neither `JAEGER_NS` nor `JAEGER_COLLECTOR_HOST` are specified, the Tracing proxy will be disabled                                                 |
| `JAEGER_COLLECTOR_HOST`       | `jaeger-collector.${JAEGER_NS}`             | Jaeger host without a port. OTEC accepts Jaeger gRPC on `14250` and Thrift HTTP on `14268` and forwards traces to this host over OTLP gRPC.                                               |
| `JAEGER_GRPC_PORT`            | `14250`                                     | Jaeger port to receive gRPC traffic and traces (over TCP)                                                                                                                                 |
| `JAEGER_AGENT_PORT`           | `14267`                                     | Destination port for Jaeger TChannel traffic. Only nginx listens on `14267`. Setting this parameter explicitly selects nginx.                                                             |
| `JAEGER_THRIFT_PORT`          | `14268`                                     | Jaeger port to receive traces in thrift format from any external clients (over HTTP)                                                                                                      |
| `JAEGER_OTEL_GRPC_PORT`       | `4317`                                      | Jaeger port to receive traces in OpenTelemetry format from any external clients (over gRPC)                                                                                               |
| `JAEGER_OTEL_HTTP_PORT`       | `4318`                                      | Jaeger port to receive traces in OpenTelemetry format from any external clients (over HTTP)                                                                                               |
| `SKIP_HOSTNAME_RESOLVING`     | `false`                                     | Disable host resolving during run and allow to run agent with pre-configured hosts without checking them                                                                                  |
| `NUMBER_OF_PODS`              | `1`                                         | Number of diag-proxy replicas (pods per deployment)                                                                                                                                       |
| `CPU_LIMIT`                   | `500m`                                      | Allow to set CPU limits for pod                                                                                                                                                           |
| `CPU_REQUEST`                 | `100m`                                      | Allow to set CPU request for pod                                                                                                                                                          |
| `MEMORY_LIMIT`                | `500Mi`                                     | Allow to set Memory limits for pod                                                                                                                                                        |
| `MEMORY_REQUEST`              | `20Mi`                                      | Allow to set Memory request for pod                                                                                                                                                       |
| `ARTIFACT_DESCRIPTOR_VERSION` | `-`                                         | Sets value for `app.kubernetes.io/version` label                                                                                                                                          |
| `IMAGE_REPOSITORY`            | `-`                                         | A Docker image to use for diag-proxy deployment                                                                                                                                           |
| `PRIORITY_CLASS_NAME`         | `-`                                         | Assigned to the Pods to prevent them from evicting                                                                                                                                        |
| `tlsConfig`                   | `-`                                         | TLS configuration for upstream application cloud profiler  i.e. collector-service and static service                                                                                      |
| `tlsConfig.enabled`           | `false`                                     | Enable or Disable TLS for upstream application cloud profiler  i.e. collector-service and static service                                                                                  |
| `tlsConfig.caCert`            | `-`                                         | CA certificate for maintaining trust between diag-proxy and TLS enabled the upstream application(Currently collector and static-service)                                                  |
| `tlsConfig.tlsCert`           | `-`                                         | TLS certificate needed for encrypted traffic between diag-proxy and TLS enabled the upstream application(Currently collector and static-service)                                          |
| `tlsConfig.tlsKey`            | `-`                                         | TLS Key needed for encrypted traffic between diag-proxy and TLS enabled the upstream application(Currently collector and static-service)                                                  |
<!-- markdownlint-enable line-length -->

### Parameter order and override

To deploy `diag-proxy` there are two sets of parameters to configure it which have relations:

* to specify the namespace name for Tracing or Profiler (that has the suffix `_NS`)
* to specify the hostname for Tracing or Profiler (that has the suffix `_HOST`)

You can specify only `*_NS` parameters, like:

```yaml
ESC_COLLECTOR_NS: profiler
JAEGER_NS: tracing
```

The hostname will be automatically calculated using the default Kubernetes Service name and namespace name.

But if you change the Kubernetes Service name of one or N components you can override hosts values
(that generated using namespace names) using `*_HOST` parameters, for example:

```yaml
ESC_COLLECTOR_NS: profiler
ESC_COLLECTOR_HOST: esc-collector-service-new.profiler-new.svc  # this value will use even if ESC_COLLECTOR_NS specified

JAEGER_NS: tracing
JAEGER_COLLECTOR_HOST: jaeger-collector-new.tracing-new.svc  # this value will use even if JAEGER_NS specified
```

## Examples

You can find examples in the document [Examples](/docs/examples.md).
