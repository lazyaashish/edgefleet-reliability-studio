"""Exercise the real app admission boundary, not a mock HTTP handler."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from edgefleet.api import create_app
from edgefleet.scenario import Scenario
from edgefleet.simulator import generate
from edgefleet.store import Store
from edgefleet.wire import encode


class LocalOriginTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "fleet.sqlite")
        self.scenario = Scenario(devices=4, ticks=150)
        self.app = create_app(self.store, self.scenario, local_port=9876)
        self.client = TestClient(self.app, base_url="http://127.0.0.1:9876")
        self.addCleanup(self.client.close)
        self.origin = "http://127.0.0.1:9876"
        sample = next(iter(generate(devices=4, ticks=150)))
        self.body = encode([(sample.sample, sample.received_tick)])

    def test_valid_navigation_and_same_origin_ingest(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/api/scenario", headers={"Sec-Fetch-Site": "none"}).status_code, 200)
        result = self.client.post("/api/ingest", content=self.body,
                                  headers={"Content-Type": "application/json",
                                           "Origin": self.origin, "Sec-Fetch-Site": "same-origin"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["inserted"], 1)
        self.assertEqual(len(self.store.snapshot()), 1)
        self.assertNotIn("access-control-allow-origin", result.headers)

    def test_foreign_host_cannot_read_or_mutate(self):
        for host in ("unrelated.invalid:9876", "127.0.0.1", "localhost:9876", "127.0.0.1:8765"):
            for method, path in (("GET", "/api/scenario"), ("GET", "/"), ("POST", "/api/ingest")):
                with self.subTest(host=host, method=method, path=path):
                    r = self.client.request(method, path, content=self.body if method=="POST" else None,
                                            headers={"Host": host, "Content-Type":"application/json"})
                    self.assertEqual(r.status_code, 403)
                    self.assertEqual(r.json()["error"], "local_origin_required")
        self.assertEqual(self.store.snapshot(), [])
        self.assertEqual(self.client.get("/api/operations").json()["routes"]["ingest"]["started"], 0)

    def test_origin_is_not_authority_or_proxy_header(self):
        for origin in ("http://unrelated.invalid:9876", "null", "https://127.0.0.1:9876", "http://127.0.0.1:9877", self.origin+"/"):
            with self.subTest(origin=origin):
                r = self.client.post("/api/ingest", content=self.body, headers={
                    "Content-Type":"application/json", "Origin":origin,
                    "X-Forwarded-Host":"127.0.0.1:9876", "X-Forwarded-Proto":"http"})
                self.assertEqual(r.status_code,403)
        self.assertEqual(self.store.snapshot(), [])

    def test_duplicate_authority_and_origin_rejected(self):
        for repeated in (
            [("Host","127.0.0.1:9876"),("Host","127.0.0.1:9876")],
            [("Origin",self.origin),("Origin","http://unrelated.invalid:9876")],
            [("Origin",self.origin),("Origin",self.origin)],
        ):
            with self.subTest(repeated=repeated):
                r = self.client.get("/api/scenario", headers=repeated)
                self.assertEqual(r.status_code,403)

    def test_cross_site_fetch_metadata_and_preflight(self):
        for site in ("cross-site", "same-site", "unknown"):
            r = self.client.get("/api/scenario",headers={"Sec-Fetch-Site":site})
            self.assertEqual(r.status_code,403)
        r = self.client.options("/api/ingest", headers={"Origin":"https://unrelated.invalid",
                                                       "Access-Control-Request-Method":"POST"})
        self.assertEqual(r.status_code,403)
        self.assertNotIn("access-control-allow-origin", r.headers)
        self.assertEqual(self.store.snapshot(), [])

    def test_no_origin_local_process_compatible(self):
        result = self.client.post("/api/ingest", content=self.body,
                                  headers={"Content-Type": "application/json"})
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json()["inserted"],1)
