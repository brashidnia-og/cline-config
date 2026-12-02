import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fake_servers import FakeServer

ROOT = Path(__file__).resolve().parents[1]
DISCOVERY = ROOT / "bin" / "lib" / "model-discovery.py"


def run_discovery(url, timeout="5"):
    return subprocess.run(
        [sys.executable, str(DISCOVERY), "--url", url, "--timeout", timeout],
        capture_output=True, text=True, timeout=60,
    )


def models_of(proc):
    assert proc.returncode == 0, f"exit={proc.returncode} stderr={proc.stderr}"
    return json.loads(proc.stdout)["models"]


class ModelDiscoveryTests(unittest.TestCase):
    def test_direct_server_reports_context(self):
        srv = FakeServer({
            "/v1/models": {"data": [
                {"id": "intel", "max_model_len": 327680},
                {"id": "nvidia", "max_model_len": 200000},
                {"id": "mystery"},
            ]},
        })
        self.addCleanup(srv.close)
        models = models_of(run_discovery(srv.v1))
        self.assertEqual(327680, models["intel"]["context"])
        self.assertEqual("direct", models["intel"]["source"])
        self.assertEqual(200000, models["nvidia"]["context"])
        self.assertIsNone(models["mystery"]["context"])
        self.assertEqual("none", models["mystery"]["source"])

    def test_router_resolves_upstreams_and_takes_min(self):
        up_a = FakeServer({
            "/v1/models": {"data": [
                {"id": "a1", "max_model_len": 100000},
                {"id": "s1", "max_model_len": 327680},
            ]},
        })
        up_b = FakeServer({
            "/v1/models": {"data": [
                {"id": "s2", "max_model_len": 200000},
            ]},
        })
        # /model/info lives on the server root, not under /v1 (LiteLLM shape).
        router = FakeServer({
            "/v1/models": {"data": [
                {"id": "a"}, {"id": "shared"}, {"id": "ghost"},
            ]},
            "/model/info": {"data": [
                {"model_name": "a", "litellm_params": {
                    "api_base": f"{up_a.v1}", "model": "openai/a1"}},
                {"model_name": "shared", "litellm_params": {
                    "api_base": f"{up_a.v1}", "model": "openai/s1"}},
                {"model_name": "shared", "litellm_params": {
                    "api_base": f"{up_b.v1}", "model": "openai/s2"}},
                {"model_name": "ghost", "litellm_params": {
                    "api_base": "http://127.0.0.1:1/v1", "model": "openai/g1"}},
            ]},
        })
        self.addCleanup(srv_close_all, up_a, up_b, router)
        models = models_of(run_discovery(router.v1))
        # Single upstream: that backend's value.
        self.assertEqual(100000, models["a"]["context"])
        self.assertEqual("upstream", models["a"]["source"])
        # Two upstreams: the minimum (a client must not believe a window
        # that any serving backend would reject).
        self.assertEqual(200000, models["shared"]["context"])
        self.assertEqual("upstream", models["shared"]["source"])
        # Unreachable upstream: unknown, never a guess.
        self.assertIsNone(models["ghost"]["context"])

    def test_non_litellm_router_stays_null(self):
        srv = FakeServer({
            "/v1/models": {"data": [
                {"id": "m1", "created": 1, "owned_by": "x"},
            ]},
            # No /model/info route at all (404): not a LiteLLM router.
        })
        self.addCleanup(srv.close)
        models = models_of(run_discovery(srv.v1))
        self.assertIsNone(models["m1"]["context"])
        self.assertEqual("none", models["m1"]["source"])

    def test_context_key_variants_and_null_input_tokens(self):
        srv = FakeServer({
            "/v1/models": {"data": [
                {"id": "k1", "max_model_len": 50000, "max_input_tokens": None},
                {"id": "k2", "context_length": 12345},
                {"id": "k3", "context_window": 22222},
                {"id": "k4", "max_sequence_length": 33333},
                {"id": "k5", "max_input_tokens": 4444},
                {"id": "k6", "max_output_tokens": 8192, "max_model_len": 65536},
                {"id": "k7", "max_model_len": 100},  # implausible (<1024): ignored
            ]},
        })
        self.addCleanup(srv.close)
        models = models_of(run_discovery(srv.v1))
        self.assertEqual(50000, models["k1"]["context"])
        self.assertEqual(12345, models["k2"]["context"])
        self.assertEqual(22222, models["k3"]["context"])
        self.assertEqual(33333, models["k4"]["context"])
        self.assertEqual(4444, models["k5"]["context"])
        self.assertEqual(65536, models["k6"]["context"])
        self.assertEqual(8192, models["k6"]["output"])
        self.assertIsNone(models["k7"]["context"])

    def test_router_min_requires_all_upstreams_resolved(self):
        # A model served by two upstreams where one cannot be inspected must
        # NOT publish the resolvable one's limit: the unknown backend might
        # have a smaller window and could still serve the alias.
        up_a = FakeServer({
            "/v1/models": {"data": [{"id": "shared", "max_model_len": 327680}]},
        })
        up_dead = FakeServer({})  # no /v1/models route at all
        router = FakeServer({
            "/v1/models": {"data": [{"id": "shared"}, {"id": "solo"}]},
            "/model/info": {"data": [
                {"model_name": "shared", "litellm_params": {
                    "api_base": f"{up_a.v1}", "model": "openai/shared"}},
                {"model_name": "shared", "litellm_params": {
                    "api_base": f"{up_dead.v1}", "model": "openai/shared"}},
                {"model_name": "solo", "litellm_params": {
                    "api_base": f"{up_a.v1}", "model": "openai/shared"}},
            ]},
        })
        self.addCleanup(srv_close_all, up_a, up_dead, router)
        models = models_of(run_discovery(router.v1))
        self.assertIsNone(models["shared"]["context"])
        self.assertEqual("none", models["shared"]["source"])
        # The single-upstream model of the same router still resolves.
        self.assertEqual(327680, models["solo"]["context"])
        self.assertEqual("upstream", models["solo"]["source"])

    def test_mixed_catalog_resolves_unreported_models_via_router(self):
        # One model self-reports a context, another does not: the router
        # lookup must still run for the unreported one (not be disabled by
        # the one direct hit).
        up_a = FakeServer({
            "/v1/models": {"data": [{"id": "lazy", "max_model_len": 90000}]},
        })
        srv = FakeServer({
            "/v1/models": {"data": [
                {"id": "eager", "max_model_len": 327680},
                {"id": "lazy"},
            ]},
            "/model/info": {"data": [
                {"model_name": "lazy", "litellm_params": {
                    "api_base": f"{up_a.v1}", "model": "openai/lazy"}},
            ]},
        })
        self.addCleanup(srv_close_all, up_a, srv)
        models = models_of(run_discovery(srv.v1))
        self.assertEqual(327680, models["eager"]["context"])
        self.assertEqual("direct", models["eager"]["source"])
        self.assertEqual(90000, models["lazy"]["context"])
        self.assertEqual("upstream", models["lazy"]["source"])

    def test_zero_output_does_not_mask_a_later_key(self):
        # "0" is not a cap: it must not stop the key scan, and a later valid
        # output field wins.
        srv = FakeServer({
            "/v1/models": {"data": [{
                "id": "m", "max_model_len": 40000,
                "max_output_tokens": "0", "max_completion_tokens": 8192,
            }]},
        })
        self.addCleanup(srv.close)
        models = models_of(run_discovery(srv.v1))
        self.assertEqual(40000, models["m"]["context"])
        self.assertEqual(8192, models["m"]["output"])

    def test_unreachable_endpoint(self):
        proc = run_discovery("http://127.0.0.1:1/v1", timeout="2")
        self.assertEqual(2, proc.returncode)
        self.assertIn("cannot reach", proc.stderr)

    def test_unparseable_response(self):
        srv = FakeServer({
            "/v1/models": {"data": "not-a-list"},
        })
        self.addCleanup(srv.close)
        proc = run_discovery(srv.v1)
        self.assertEqual(3, proc.returncode)

    def test_bare_root_url_without_v1(self):
        srv = FakeServer({
            "/models": {"data": [{"id": "m", "max_model_len": 9999}]},
        })
        self.addCleanup(srv.close)
        models = models_of(run_discovery(srv.root))
        self.assertEqual(9999, models["m"]["context"])


def srv_close_all(*servers):
    for s in servers:
        s.close()


if __name__ == "__main__":
    unittest.main()
