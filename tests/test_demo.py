import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from fastapi.testclient import TestClient
from edgefleet.demo import build_demo
from edgefleet.scenario import Scenario
from edgefleet.api import create_app
from edgefleet.store import Store

class DemoTests(unittest.TestCase):
    def test_export_matches_backend(self):
        demo=build_demo()
        self.assertTrue(demo["synthetic"])
        self.assertEqual(demo["seed_result"],{"deliveries":2882,"inserted":2870,"duplicates":12})
        self.assertEqual(demo["replay_result"],{"deliveries":2882,"inserted":0,"duplicates":2882})
        self.assertEqual(len(demo["timeline"]),24)
        self.assertEqual(sum(x["cohorts"]["baseline"]["missing"] for x in demo["timeline"]),10)
        self.assertEqual(sum(x["cohorts"]["candidate"]["delayed"] for x in demo["timeline"]),15)
        with TemporaryDirectory() as temp,TestClient(create_app(Store(Path(temp)/"live.sqlite"),Scenario(),True),base_url="http://127.0.0.1:8765") as client:
            for path,mime in [("/","text/html"),("/style.css","text/css"),("/app.js","javascript"),("/data/fixture.json","application/json")]:
                asset=client.get(path)
                self.assertEqual(asset.status_code,200,path)
                self.assertIn(mime,asset.headers["content-type"])
            self.assertEqual(client.get("/data/fixture.json").json(),demo)
            for view in demo["views"]:
                w=view["report"]["window"]
                live=client.get("/api/window",params={"start":w["start"],"end":w["end_exclusive"],"as_of":w["as_of"]})
                self.assertEqual(live.status_code,200)
                self.assertEqual(live.json(),view["report"])
            for f in demo["label_study"]["frames"]:
                response=client.get("/api/label-study",params={"as_of":f["study"]["as_of"]})
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.json(),f)
        by_id={v["id"]:v["report"]["decision"]["state"] for v in demo["views"]}
        self.assertEqual(by_id["backlog"],"hold")
        self.assertEqual(by_id["recovered"],"review")
        self.assertEqual(by_id["dropout"],"hold")
        self.assertEqual(by_id["degraded"],"block")
    def test_export_repeatability(self):
        self.assertEqual(build_demo(),build_demo())

if __name__=="__main__": unittest.main()
