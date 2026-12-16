#!/usr/bin/env python3

import subprocess
import unittest

import yaml


class ChartTest(unittest.TestCase):
    def render(self, values, *, otec, expected_image=None):
        command = ["helm", "template", "diag-proxy", "charts/diag-proxy", "--namespace", "diag-proxy"]
        for key, value in values.items():
            command.extend(["--set", f"{key}={value}"])
        documents = list(yaml.safe_load_all(subprocess.check_output(command, text=True)))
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
        container_ports = {port["containerPort"] for port in container["ports"]}
        required = {1715, 8080, 9411, 4317, 4318, 14250, 14268, 8888}
        if otec:
            self.assertNotIn(14267, ports)
            self.assertNotIn(14267, container_ports)
        else:
            required.add(14267)
        for port in required:
            self.assertEqual(ports.get(port), port, f"Service port {port}")
            self.assertIn(port, container_ports)

        mounts = {mount["mountPath"] for mount in container["volumeMounts"]}
        if otec:
            self.assertNotIn("/etc/nginx/certs", mounts)
            self.assertNotIn("Secret", [doc["kind"] for doc in documents])
            self.assertIn("/conf", mounts)
            self.assertIn("/etc/gateway/rules", mounts)
        else:
            self.assertIn("/etc/nginx/conf.d", mounts)
            self.assertIn("/tmp", mounts)
        return documents, container

    def test_otlp_routing(self):
        for mode in ("passthrough", "discard"):
            with self.subTest(mode=mode):
                values = {} if mode == "passthrough" else {"gateway.traces.otlp": mode}
                documents, container = self.render(values, otec=True)
                self.assertIn("qubership-open-telemetry-collector@sha256:", container["image"])
                data = next(doc["data"] for doc in documents if "otel.yaml" in doc.get("data", {}))
                config = yaml.safe_load(data["otel.yaml"])
                extensions = config["extensions"]
                self.assertEqual(extensions["profiler_tcp"]["upstream"], "esc-collector-service.profiler.svc:1715")
                self.assertEqual(
                    extensions["profiler_dumps"]["upstream"], "http://esc-static-service.profiler.svc:8080"
                )
                exporters = config["exporters"]
                self.assertEqual(exporters["otlp_grpc"]["endpoint"], "jaeger-collector.jaeger.svc:4317")
                self.assertEqual(exporters["otlp_http"]["endpoint"], "http://jaeger-collector.jaeger.svc:4318")
                self.check_pipelines(config["service"]["pipelines"], mode)

    def check_pipelines(self, pipelines, mode):
        for transport in ("grpc", "http"):
            for signal in ("traces", "metrics", "logs"):
                name = f"{signal}/otlp-{transport}"
                discard = mode == "discard" and signal == "traces"
                exporter = "nop" if discard else f"otlp_{transport}"
                self.assertEqual(pipelines[name]["receivers"], [f"otlp/{transport}"], name)
                self.assertEqual(pipelines[name]["exporters"], [exporter], name)

    def test_nginx_tls(self):
        values = {
            "tlsConfig.enabled": "true",
            "tlsConfig.caCert": "ci-ca",
            "tlsConfig.tlsCert": "ci-cert",
            "tlsConfig.tlsKey": "ci-key",
        }
        documents, container = self.render(values, otec=False)
        self.assertIn("/etc/nginx/certs", [m["mountPath"] for m in container["volumeMounts"]])
        self.assertIn({"name": "ESC_SSL_ENABLED", "value": "true"}, container["env"])
        self.assertIn("tls-assets-nc-diag-agent", [d["metadata"]["name"] for d in documents if d["kind"] == "Secret"])

    def test_image_selection_without_tls(self):
        legacy = {"IMAGE_REPOSITORY": "stand/diag-proxy", "TAG": "main"}
        self.render(legacy, otec=False, expected_image="stand/diag-proxy:main")

        image = "stand/qubership-otec:gateway"
        self.render({**legacy, "gateway.image": image}, otec=True, expected_image=image)


if __name__ == "__main__":
    unittest.main()
