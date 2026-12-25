import subprocess
import unittest

import yaml


def helm_template(values):
    command = ["helm", "template", "diag-proxy", "charts/diag-proxy", "--namespace", "diag-proxy"]
    for key, value in values.items():
        command.extend(["--set", f"{key}={value}"])
    return command


def mounted_yaml(documents, pod, container, path):
    directory, filename = path.rsplit("/", 1)
    mount = next(m for m in container["volumeMounts"] if m["mountPath"] == directory)
    volume = next(v for v in pod["volumes"] if v["name"] == mount["name"])
    config_maps = {d["metadata"]["name"]: d["data"] for d in documents if d["kind"] == "ConfigMap"}
    return yaml.safe_load(config_maps[volume["configMap"]["name"]][filename])


def collector_config(documents):
    pod = next(doc["spec"]["template"]["spec"] for doc in documents if doc["kind"] == "Deployment")
    (container,) = pod["containers"]
    path = next(arg.split("=", 1)[1] for arg in container["args"] if arg.startswith("--config="))
    return mounted_yaml(documents, pod, container, path)


class ChartTest(unittest.TestCase):
    def render(self, values, *, otec, expected_image=None, profiler_ports=(1715, 8080), tracing=True):
        documents = list(yaml.safe_load_all(subprocess.check_output(helm_template(values), text=True)))
        service = next(doc["spec"] for doc in documents if doc["kind"] == "Service")
        pod = next(doc["spec"]["template"] for doc in documents if doc["kind"] == "Deployment")
        selector = service["selector"]
        self.assertTrue(selector)
        for key, value in selector.items():
            self.assertEqual(pod["metadata"]["labels"].get(key), value, f"Service selector {key}")

        (container,) = pod["spec"]["containers"]
        if expected_image:
            self.assertEqual(container["image"], expected_image)
        ports = {port["port"]: port["targetPort"] for port in service["ports"]}
        container_ports = {port["name"]: port["containerPort"] for port in container["ports"]}
        tracing_ports = {9411, 4317, 4318, 14250, 14268}
        required = {*profiler_ports, 8888}
        if tracing:
            required.update(tracing_ports)
        if not otec:
            required.add(14267)
        for port in required:
            self.assertEqual(ports.get(port), port, f"Service port {port}")
            self.assertIn(port, container_ports.values())
        for port in {1715, 8080, 14267, *tracing_ports} - required:
            self.assertNotIn(port, ports)
            self.assertNotIn(port, container_ports.values())

        mounts = {mount["mountPath"] for mount in container["volumeMounts"]}
        if otec:
            self.assertNotIn("/etc/nginx/certs", mounts)
            self.assertNotIn("Secret", [doc["kind"] for doc in documents])
            self.assertIn("/conf", mounts)
            self.assertIn("/etc/gateway/rules", mounts)
            config = collector_config(documents)
            active = config["service"]["extensions"]
            self.assertIn("health_check", active)
            health = config["extensions"]["health_check"]
            for name in ("livenessProbe", "readinessProbe"):
                probe = container[name]["httpGet"]
                port = container_ports[probe["port"]]
                self.assertEqual(health["endpoint"], f"0.0.0.0:{port}", name)
                self.assertEqual(health.get("path"), probe["path"], name)
            for name, port in (("profiler_tcp", 1715), ("profiler_dumps", 8080)):
                self.assertEqual(name in active, port in profiler_ports, name)
                if name in active:
                    self.assertEqual(config["extensions"][name]["endpoint"], f"0.0.0.0:{ports[port]}", name)
            if tracing:
                receivers = config["receivers"]
                listeners = {
                    4317: receivers["otlp/grpc"]["protocols"]["grpc"],
                    4318: receivers["otlp/http"]["protocols"]["http"],
                    14250: receivers["jaeger"]["protocols"]["grpc"],
                    14268: receivers["jaeger"]["protocols"]["thrift_http"],
                    9411: receivers["zipkin"],
                }
                for port, listener in listeners.items():
                    self.assertEqual(listener["endpoint"], f"0.0.0.0:{ports[port]}", port)
        else:
            self.assertIn("/etc/nginx/conf.d", mounts)
            self.assertIn("/tmp", mounts)
        return documents, container

    def test_profiler_only(self):
        values = {"JAEGER_NS": "", "JAEGER_COLLECTOR_HOST": ""}
        documents, _ = self.render(values, otec=True, tracing=False)
        config = collector_config(documents)
        pipelines = config["service"]["pipelines"] or {}
        self.assertIn("traces/internal", pipelines)
        pipeline = pipelines["traces/internal"]
        (receiver,) = pipeline["receivers"]
        receivers = config["receivers"] or {}
        self.assertIn(receiver, receivers)
        endpoint = receivers[receiver]["protocols"]["grpc"]["endpoint"]
        self.assertRegex(endpoint, r"^127\.0\.0\.1:[1-9]\d*$")
        self.assertEqual(pipeline["exporters"], ["nop"])
        self.assertIn("nop", config["exporters"] or {})

    def test_independent_profiler_inputs(self):
        for key, host, port in (
            ("ESC_COLLECTOR_HOST", "profiler-collector-agent.profiler.svc", 1715),
            ("ESC_STATIC_HOST", "cloud-profiler-dumps-collector.profiler.svc", 8080),
        ):
            with self.subTest(key=key):
                self.render({"ESC_COLLECTOR_NS": "", key: host}, otec=True, profiler_ports=(port,))

    def test_independent_profiler_discard(self):
        for discarded, forwarded in (("tcp", "dumps"), ("dumps", "tcp")):
            with self.subTest(discarded=discarded):
                documents, _ = self.render({f"gateway.{discarded}.mode": "discard"}, otec=True)
                extensions = collector_config(documents)["extensions"]
                self.assertEqual(extensions[f"profiler_{discarded}"]["mode"], "discard")
                self.assertEqual(extensions[f"profiler_{forwarded}"]["mode"], "passthrough")

    def test_explicit_destinations(self):
        values = {
            "ESC_COLLECTOR_NS": "profiler",
            "ESC_COLLECTOR_HOST": "profiler-collector-agent.profiler.svc",
            "ESC_COLLECTOR_PORT": "1717",
            "ESC_STATIC_HOST": "cloud-profiler-dumps-collector.profiler.svc",
            "ESC_STATIC_PORT": "8000",
            "JAEGER_NS": "jaeger",
            "JAEGER_COLLECTOR_HOST": "jaeger-collector.tracing.svc",
            "JAEGER_OTEL_GRPC_PORT": "14317",
            "JAEGER_OTEL_HTTP_PORT": "14318",
        }
        documents, _ = self.render(values, otec=True)
        config = collector_config(documents)
        extensions = config["extensions"]
        self.assertEqual(extensions["profiler_tcp"]["upstream"], "profiler-collector-agent.profiler.svc:1717")
        self.assertEqual(
            extensions["profiler_dumps"]["upstream"], "http://cloud-profiler-dumps-collector.profiler.svc:8000"
        )
        exporters = config["exporters"]
        self.assertEqual(exporters["otlp_grpc"]["endpoint"], "jaeger-collector.tracing.svc:14317")
        self.assertEqual(exporters["otlp_http"]["endpoint"], "http://jaeger-collector.tracing.svc:14318")

    def test_rule_updates(self):
        templates = []
        for mode in ("discard", "passthrough"):
            values = {"gateway.rules[0].match.namespace": "app-pr", "gateway.rules[0].mode": mode}
            documents, container = self.render(values, otec=True)
            pod = next(doc["spec"]["template"] for doc in documents if doc["kind"] == "Deployment")
            templates.append(pod)
            path = "/etc/gateway/rules/rules.yaml"
            extensions = collector_config(documents)["extensions"]
            for name in ("profiler_tcp", "profiler_dumps"):
                self.assertEqual(extensions[name].get("rules_file"), path, name)
            rules = mounted_yaml(documents, pod["spec"], container, path)["rules"]
            self.assertEqual(rules, [{"match": {"namespace": "app-pr"}, "mode": mode}])
        self.assertEqual(templates[0], templates[1])

    def test_otlp_routing(self):
        for values in ({}, {"gateway.traces.otlp": "discard"}, {"JAEGER_NS": "123", "ESC_COLLECTOR_NS": "456"}):
            with self.subTest(values=values):
                mode = values.get("gateway.traces.otlp", "passthrough")
                esc = values.get("ESC_COLLECTOR_NS", "profiler")
                jaeger = values.get("JAEGER_NS", "jaeger")
                documents, container = self.render(values, otec=True)
                self.assertIn("qubership-open-telemetry-collector@sha256:", container["image"])
                config = collector_config(documents)
                extensions = config["extensions"]
                self.assertEqual(extensions["profiler_tcp"]["upstream"], f"esc-collector-service.{esc}.svc:1715")
                self.assertEqual(extensions["profiler_dumps"]["upstream"], f"http://esc-static-service.{esc}.svc:8080")
                exporters = config["exporters"]
                self.assertEqual(exporters["otlp_grpc"]["endpoint"], f"jaeger-collector.{jaeger}.svc:4317")
                self.assertEqual(exporters["otlp_http"]["endpoint"], f"http://jaeger-collector.{jaeger}.svc:4318")
                self.check_pipelines(config["service"]["pipelines"], mode)

    def check_pipelines(self, pipelines, mode):
        for transport in ("grpc", "http"):
            for signal in ("traces", "metrics", "logs"):
                name = f"{signal}/otlp-{transport}"
                discard = mode == "discard" and signal == "traces"
                exporter = "nop" if discard else f"otlp_{transport}"
                self.assertEqual(pipelines[name]["receivers"], [f"otlp/{transport}"], name)
                self.assertEqual(pipelines[name]["exporters"], [exporter], name)

    def test_independent_trace_discard(self):
        for discarded, forwarded in (("jaeger", "zipkin"), ("zipkin", "jaeger")):
            with self.subTest(discarded=discarded):
                documents, _ = self.render({f"gateway.traces.{discarded}": "discard"}, otec=True)
                pipelines = collector_config(documents)["service"]["pipelines"]
                self.assertEqual(pipelines["traces/jaeger"]["receivers"], ["jaeger"])
                self.assertEqual(pipelines["traces/zipkin"]["receivers"], ["zipkin"])
                self.assertEqual(pipelines[f"traces/{discarded}"]["exporters"], ["nop"])
                self.assertEqual(pipelines[f"traces/{forwarded}"]["exporters"], ["otlp_grpc"])

    def test_legacy_destinations(self):
        for key, value in (
            ("ZIPKIN_COLLECTOR_HOST", "jaeger-collector.tracing.svc"),
            ("ZIPKIN_COLLECTOR_PORT", "9999"),
            ("JAEGER_GRPC_PORT", "9999"),
            ("JAEGER_AGENT_PORT", "9999"),
            ("JAEGER_THRIFT_PORT", "9999"),
        ):
            with self.subTest(key=key):
                values = {key: value, "gateway.image": "stand/qubership-otec:gateway"}
                _, container = self.render(values, otec=False, expected_image="ghcr.io/netcracker/diag-proxy:main")
                self.assertIn({"name": key, "value": value}, container["env"])

    def test_nginx_rejects_gateway_options(self):
        rules = {"gateway.rules[0].match.namespace": "app-pr", "gateway.rules[0].mode": "discard"}
        for option in ({"gateway.tcp.mode": "discard"}, rules):
            with self.subTest(option=option):
                command = helm_template({"JAEGER_GRPC_PORT": "9999", **option})
                result = subprocess.run(command, capture_output=True, text=True, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Gateway rules and discard require OTEC", result.stderr)

    def test_nginx_tls(self):
        values = {
            "tlsConfig.enabled": "true",
            "tlsConfig.caCert": "ci-ca",
            "tlsConfig.tlsCert": "ci-cert",
            "tlsConfig.tlsKey": "ci-key",
        }
        for override in ({}, {"gateway.image": "stand/qubership-otec:gateway"}):
            with self.subTest(override=override):
                documents, container = self.render(
                    {**values, **override}, otec=False, expected_image="ghcr.io/netcracker/diag-proxy:main"
                )
                self.assertIn("/etc/nginx/certs", [m["mountPath"] for m in container["volumeMounts"]])
                self.assertIn({"name": "ESC_SSL_ENABLED", "value": "true"}, container["env"])
                secrets = [d["metadata"]["name"] for d in documents if d["kind"] == "Secret"]
                self.assertIn("tls-assets-nc-diag-agent", secrets)

    def test_image_selection_without_tls(self):
        legacy = {"IMAGE_REPOSITORY": "stand/diag-proxy", "TAG": "main"}
        for tag in ("main", "0", "false", "1"):
            with self.subTest(tag=tag):
                self.render({**legacy, "TAG": tag}, otec=False, expected_image=f"stand/diag-proxy:{tag}")

        image = "stand/qubership-otec:gateway"
        self.render({**legacy, "gateway.image": image}, otec=True, expected_image=image)


if __name__ == "__main__":
    unittest.main()
