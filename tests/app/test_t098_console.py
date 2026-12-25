"""T-098: web console (application/console, ADR-0021): configuration, queries, routes and interface files.

Dependencies are fakes, except in the last test, which runs the image. All data is SYNTHETIC.
"""
import contextlib
import csv
import importlib.util
import json
import re
import sys
import time
import urllib.request
import uuid
from datetime import datetime, timezone

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from tests._lib.images import TEST_LABEL, build_image, free_port
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import require_docker, run

CONSOLE = REPO_ROOT / "application" / "console"
STATIC = CONSOLE / "chronos_console" / "static"
MODULES = [STATIC / (name + ".js") for name in ("app", "charts", "core", "demos", "fraud", "infrastructure", "learning", "overview", "scene", "tools")]
RULES = REPO_ROOT / "observability" / "alerts" / "chronosml-rules.yml"

sys.path.insert(0, str(CONSOLE))
from chronos_console import api, monitoring, store  # noqa: E402
from chronos_console.__main__ import main  # noqa: E402
from chronos_console.config import ConfigError, load_config  # noqa: E402

ENV = {"POSTGRES_HOST": "db", "POSTGRES_PORT": "5432", "POSTGRES_USER": "chronos", "POSTGRES_PASSWORD": "test-placeholder",
       "POSTGRES_DB": "chronosml", "VM_URL": "http://vm:8428/", "INFERENCE_URL": "http://inference-api:8000",
       "LINK_GRAFANA": "http://localhost:3000"}
WHEN = datetime(2026, 12, 24, 14, 5, 6, 789012, tzinfo=timezone.utc)
ROW = (uuid.UUID("7c9e6679-7425-40de-944b-e07fc1f90ae7"), uuid.UUID("0f8fad5b-d9cb-469f-a165-70867728950e"),
       "kafka:transactions:2:18453", 0.9132, "fraud", "3", 1, WHEN, WHEN)


# ---------------------------------------------------------------- fakes
class FakeDatabase:
    """Answers psycopg.connect(); each query pops the next result."""

    def __init__(self, *results, error=None):
        self.results, self.error, self.queries, self.kwargs, self.closed = list(results), error, [], [], 0

    def __call__(self, **kwargs):
        self.kwargs.append(kwargs)
        if self.error:
            raise self.error
        return self

    @contextlib.contextmanager
    def cursor(self):
        yield self

    def execute(self, sql, params):
        self.queries.append((sql, params))
        sql % {name: "x" for name in params}  # every placeholder has a value, every other % is doubled

    def fetchall(self):
        return self.results.pop(0)

    def close(self):
        self.closed += 1


def vm_client(answers=None, status=200):
    """VictoriaMetrics whose answer depends on the query; `answers` maps a part of a query to a result."""
    seen = []

    def handler(request):
        query = request.url.params["query"]
        seen.append(dict(request.url.params))
        result = next((r for part, r in (answers or {}).items() if part in query), [])
        return httpx.Response(status, json={"status": "success", "data": {"result": result}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    client.seen = seen
    return client


def inference_client(status=200, body=None, error=None):
    seen = []

    def handler(request):
        seen.append((request.url.path, request.content))
        if error:
            raise error
        return httpx.Response(status, json=body)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    client.seen = seen
    return client


READY = {"status": "ready", "model_version": "3", "model_name": "chronosml-fraud", "checks": {"model": "ok"}}


def make(database=None, vm=None, inference=None):
    cfg = load_config(ENV)
    app = api.create_app(cfg, store.DecisionStore(cfg, connect=database or FakeDatabase([(1,)])),
                         monitoring.Monitoring(cfg.vm_url, vm or vm_client()),
                         monitoring.Inference(cfg.inference_url, inference or inference_client(body=READY)))
    return TestClient(app)


def value(number, **labels):
    return [{"metric": labels, "value": [0, str(number)]}]


# ---------------------------------------------------------------- configuration
def test_configuration():
    cfg = load_config(ENV)
    assert (cfg.vm_url, cfg.fraud_threshold, cfg.links) == ("http://vm:8428", 0.5, {"grafana": "http://localhost:3000"})
    assert "test-placeholder" not in repr(cfg)


def test_missing_variables_are_all_named():
    with pytest.raises(ConfigError) as exc:
        load_config({"POSTGRES_HOST": "db", "POSTGRES_PORT": " "})
    for name in ("POSTGRES_PORT", "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB", "VM_URL", "INFERENCE_URL"):
        assert name in str(exc.value)
    assert main(environ={}, run=lambda *a: pytest.fail("started without configuration")) == 2


@pytest.mark.parametrize("name,bad", [
    ("POSTGRES_PORT", "0"), ("FRAUD_THRESHOLD", "nan"), ("FRAUD_THRESHOLD", "2"), ("LOG_LEVEL", "LOUD"),
    ("VM_URL", "file:///etc/passwd"), ("LINK_MLFLOW", "javascript:alert(1)"), ("INFERENCE_URL", "http://a:b@host")])
def test_invalid_values_are_refused_without_being_printed(name, bad):
    with pytest.raises(ConfigError) as exc:
        load_config({**ENV, name: bad})
    assert name in str(exc.value) and "a:b" not in str(exc.value)


def test_main_starts_the_application():
    started = []
    assert main(environ=ENV, run=lambda app, level: started.append((app.title, level))) == 0
    assert started == [("ChronosML console", "INFO")]


# ---------------------------------------------------------------- store
def test_connections_are_read_only_limited_in_time_and_closed():
    db = FakeDatabase([(1,)])
    assert store.DecisionStore(load_config(ENV), connect=db).ping()
    options = db.kwargs[0]["options"]
    assert "default_transaction_read_only=on" in options and "statement_timeout=" in options
    assert db.closed == 1


def test_no_query_can_write():
    source = (CONSOLE / "chronos_console" / "store.py").read_text(encoding="utf-8")
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE)\b", source)


def test_id_prefix_becomes_a_primary_key_range():
    assert store.id_range("7C9E-66") == ("7c9e6600-0000-0000-0000-000000000000", "7c9e66ff-ffff-ffff-ffff-ffffffffffff")
    for bad in ("", "-", "xyz", "'; --", "a" * 33):
        with pytest.raises(store.FilterError):
            store.id_range(bad)


def test_page_marker_round_trip():
    assert store.decode_cursor(store.encode_cursor(WHEN, ROW[0])) == (WHEN, str(ROW[0]))
    for bad in ("x", "1_2", "9" * 18 + "_" + "a" * 32, "1_" + "g" * 32):
        with pytest.raises(store.FilterError):
            store.decode_cursor(bad)


def test_filters_are_parameters_and_never_text():
    where, params = store.build_filter("1h", "missed", "7c9e", 0.25, store.encode_cursor(WHEN, ROW[0]))
    assert "label = 1" in where and "7c9e" not in where and "0.25" not in where
    assert params["seconds"] == 3600 and params["min_score"] == 0.25 and params["before_at"] == WHEN


def test_pages():
    db = FakeDatabase([ROW, ROW, ROW])
    page = store.DecisionStore(load_config(ENV), connect=db).decisions("24h", limit=2)
    assert len(page["items"]) == 2 and page["next"] == store.encode_cursor(WHEN, ROW[0])
    assert page["items"][0]["created_at"] == "2026-12-24T14:05:06.789Z"
    assert db.queries[0][1]["limit"] == 3
    last = store.DecisionStore(load_config(ENV), connect=FakeDatabase([ROW])).decisions("24h", limit=2)
    assert last["next"] is None


def test_live_view_samples_only_the_legitimate_transactions():
    legit = ROW[:4] + ("legit",) + ROW[5:]
    db = FakeDatabase([(90005, 5)], [ROW], [legit])
    result = store.DecisionStore(load_config(ENV), connect=db).live("15m")
    assert (result["total"], result["flagged"], result["sample_step"]) == (90005, 5, 150)
    assert "hashtext" not in db.queries[1][0] and db.queries[2][1]["step"] == 150
    empty = store.DecisionStore(load_config(ENV), connect=FakeDatabase([(0, 0)], [], [])).live("5m")
    assert empty["sample_step"] == 1 and empty["alerts"] == [] and empty["others"] == []


def test_version_results():
    db = FakeDatabase([("3", 1000, 10, 900, 8, 1, 2, WHEN, 5, 1), ("2", 50, 0, 0, 0, 0, 0, WHEN, 0, 0)])
    new, old = store.DecisionStore(load_config(ENV), connect=db).versions("24h")
    assert new["precision"] == pytest.approx(8 / 9) and new["recall"] == pytest.approx(0.8)
    assert new["review"] == 5 and new["recall_with_review"] == pytest.approx(0.9)
    assert old["precision"] is None and old["recall"] is None


def test_statistics_put_every_decision_in_one_bucket_and_one_bin():
    first = datetime(2026, 12, 24, 13, 5, tzinfo=timezone.utc)
    now, slot = first.timestamp() + 600, int(first.timestamp()) // 15
    db = FakeDatabase([(first,)], [(slot, "1", 1, "legit", 0, False, 900, 90.0), (slot, "1", 20, "fraud", 1, True, 6, 6.0),
                                   (slot + 2, "2", 5, "legit", 1, True, 2, 2.0), (slot + 2, "2", 1, "legit", 1, False, 1, 1.0),
                                   (slot + 40, "2", 12, "fraud", 0, True, 3, 0.0), (slot + 40, "2", 1, "legit", None, False, 88, None)])
    stats = store.DecisionStore(load_config(ENV), connect=db).stats("24h", now)
    assert stats["totals"] == {"total": 1000, "flagged": 9, "labelled": 912, "caught": 6, "false_alarms": 3, "missed": 3, "review": 2, "review_frauds": 2}
    assert stats["step"] == 15 and stats["from"] == slot * 15 and {len(v) for v in stats["buckets"].values()} == {41}
    assert stats["buckets"]["missed"][2] == 3 and stats["versions"]["1"][0] == 906 and sum(stats["versions"]["2"]) == 94
    assert stats["scores"]["fraud"][19] == 6 and stats["scores"]["fraud"][4] == 2 and stats["scores"]["unknown"][0] == 88
    assert stats["delay"] == pytest.approx(0.099)
    empty = store.DecisionStore(load_config(ENV), connect=FakeDatabase([(None,)])).stats("7d", now)
    assert empty["totals"]["total"] == 0 and empty["delay"] is None and len(empty["buckets"]["total"]) <= store.MAX_BUCKETS


# ---------------------------------------------------------------- monitoring
def test_history_has_sixty_cells_and_leaves_the_chaos_namespace_out():
    client = vm_client({"up{": [{"metric": {"service": "producer"}, "values": [[1000, "1"], [1060, "0.5"]]}],
                        "ALERTS{": [{"metric": {"alertname": "ConsumerLagHigh"}, "values": [[1060, "1"]]}]})
    history = monitoring.Monitoring("http://vm", client).history("1h", now=7230.0)
    assert (history["now"], history["seconds"], history["step"]) == (7200, 3600, 60)
    assert history["services"] == {"producer": [[1000.0, 1.0], [1060.0, 0.5]]} and history["alerts"] == {"ConsumerLagHigh": [[1060.0, 1.0]]}
    assert history["drift"] == [] and 'namespace!="chronosml-test"' in client.seen[0]["query"]
    assert (int(client.seen[0]["end"]) - int(client.seen[0]["start"])) / 60 + 1 == monitoring.HISTORY_CELLS


def test_old_or_invalid_forecast_is_not_shown():
    for age, forecast, expected in ((10, 80, 80.0), (121, 80, None), (10, -1, None), (10, "NaN", None)):
        client = vm_client({"timestamp": value(age), "chronosml_forecast_requests_per_second": value(forecast)})
        assert monitoring.Monitoring("http://vm", client).current()["forecast"] == expected


def test_forecast_is_placed_at_the_moment_it_announces():
    client = vm_client({"forecast": [{"metric": {}, "values": [[1000, "5"], [1015, "NaN"]]}],
                        "consumed": [{"metric": {}, "values": [[1000, "4"]]}]})
    series = monitoring.Monitoring("http://vm", client).series("15m", now=2007.0)
    assert series["forecast"] == [[1300.0, 5.0]] and series["rate"] == [[1000.0, 4.0]] and series["lag"] == []
    rate, forecast = client.seen[0], client.seen[1]
    assert int(rate["end"]) == 1995 and int(rate["end"]) - int(rate["start"]) == 900
    assert int(rate["start"]) - int(forecast["start"]) == 300


def test_chaos_namespace_is_never_counted():
    for name in ("rate", "scoring_p99", "lag", "replicas"):
        assert 'namespace!="chronosml-test"' in monitoring.SERIES[name], name


def test_services_and_alerts():
    up = [{"metric": {"service": s, "namespace": n}, "value": [0, v]} for s, n, v in (
        ("inference-api", "chronosml-app", "1"), ("inference-api", "chronosml-app", "0"),
        ("inference-api", "chronosml-test", "0"), ("grafana", "", "0"), ("producer", "", "0"))]
    fired = [{"metric": {"alertname": n, "severity": s, "service": "x"}, "value": [0, "1"]} for n, s in (
        ("B", "info"), ("C", "warning"), ("A", "critical"), ("C", "warning"))]
    vm = monitoring.Monitoring("http://vm", vm_client({"up{": up, "ALERTS": fired}))
    assert vm.services() == [{"service": "inference-api", "up": 1, "total": 2}, {"service": "producer", "up": 0, "total": 1}]
    assert [a["name"] for a in vm.alerts()] == ["A", "C", "B"]


# ---------------------------------------------------------------- routes
def test_operations_routes():
    client = make()
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/ready").status_code == 200
    assert 'chronosml_errors_total{service="console",type="db"} 0' in client.get("/metrics").text


def test_interface_files_and_headers():
    client = make()
    page = client.get("/")
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    policy = page.headers["content-security-policy"]
    assert "default-src 'none'" in policy and "unsafe" not in policy
    assert page.headers["x-content-type-options"] == "nosniff"
    for name in api.FILES:
        assert client.get("/static/" + name).status_code == 200, name
    assert {*api.FILES, "index.html"} == {p.name for p in STATIC.iterdir()}
    for bad in ("/static/index.html", "/static/..%2Fapi.py", "/static/%2e%2e/api.py", "/nothing"):
        assert client.get(bad).status_code == 404, bad


def test_status_when_everything_answers():
    vm = vm_client({"up{": value(1, service="producer"), "consumed": value(50)})
    body = make(FakeDatabase([(1,)]), vm).get("/api/status").json()
    assert body["inference"]["model_version"] == "3" and body["database"] is True
    assert body["now"]["rate"] == 50 and body["services"][0]["service"] == "producer" and body["alerts"] == []


def test_status_still_answers_when_everything_is_down():
    client = make(FakeDatabase(error=OSError("secret detail")), vm_client(status=500), inference_client(error=httpx.ConnectError("x")))
    response = client.get("/api/status")
    assert response.status_code == 200
    body = response.json()
    assert body["inference"]["reachable"] is False and body["database"] is False
    assert body["now"] is body["services"] is body["alerts"] is None
    assert 'type="db"} 1' in client.get("/metrics").text


def test_answers_are_shared_for_a_few_seconds():
    db = FakeDatabase([(1, 0)], [], [])
    client = make(db)
    assert client.get("/api/live").json() == client.get("/api/live").json()
    assert len(db.queries) == 3


def test_errors_are_clear_and_hide_details():
    down = make(FakeDatabase(error=OSError("secret detail")), vm_client(status=500))
    for path, code in (("/api/live", "database_unavailable"), ("/api/decisions", "database_unavailable"),
                       ("/api/model", "database_unavailable"), ("/api/stats", "database_unavailable"),
                       ("/api/series", "metrics_unavailable"), ("/api/history", "metrics_unavailable")):
        response = down.get(path)
        assert response.status_code == 503 and response.json()["error"]["code"] == code, path
        assert "secret" not in response.text
    slow = OSError("canceled")
    slow.sqlstate = "57014"
    assert make(FakeDatabase(error=slow)).get("/api/decisions").json()["error"]["code"] == "too_slow"


@pytest.mark.parametrize("path", ["/api/live?period=24h", "/api/decisions?period=1y", "/api/decisions?outcome=x", "/api/decisions?q=xyz",
                                  "/api/decisions?min_score=2", "/api/decisions?min_score=nan", "/api/decisions?limit=0", "/api/decisions?before=x"])
def test_invalid_filters_are_refused(path):
    response = make(FakeDatabase([])).get(path)
    assert response.status_code == 422 and response.json()["error"]["code"] == "validation_error"


def test_model_page_survives_missing_metrics():
    body = make(FakeDatabase([]), vm_client(status=500)).get("/api/model").json()
    assert body == {"versions": [], "quality": None}


def test_export():
    response = make(FakeDatabase([ROW])).get("/api/decisions.csv?outcome=fraud")
    header, line, end = response.text.split("\r\n")
    assert header == ",".join(store.COLUMNS) and line.startswith("7c9e6679-") and end == ""
    assert "attachment" in response.headers["content-disposition"]


def test_score_is_sent_unchanged_to_the_inference_api():
    answer = {"fraud_score": 0.9, "decision": "fraud"}
    inference = inference_client(body=answer)
    response = make(inference=inference).post("/api/score", content=b'{"amount": 1}', headers={"content-type": "application/json"})
    assert response.status_code == 200 and response.json()["decision"] == "fraud" and response.json()["milliseconds"] >= 0
    assert inference.seen == [("/predict", b'{"amount": 1}')]


def test_score_errors():
    json_type = {"content-type": "application/json"}
    refused = {"error": {"code": "validation_error", "message": "features.V3 is missing", "request_id": "1"}}
    response = make(inference=inference_client(422, refused)).post("/api/score", content=b"{}", headers=json_type)
    assert response.status_code == 422 and response.json() == refused
    down = make(inference=inference_client(error=httpx.ConnectError("x"))).post("/api/score", content=b"{}", headers=json_type)
    assert down.status_code == 503 and down.json()["error"]["code"] == "inference_unavailable"
    client = make()
    assert client.post("/api/score", content=b"{}", headers={"content-type": "text/plain"}).status_code == 415
    assert client.post("/api/score", content=b"x" * (api.MAX_BODY_BYTES + 1), headers=json_type).status_code == 413
    assert client.get("/api/score").status_code == 405


# ---------------------------------------------------------------- interface texts
def _texts():
    source = (STATIC / "i18n.js").read_text(encoding="utf-8")
    blocks = {}
    for name in ("fr", "en"):
        block = re.search(r"^const %s = \{\n(.*?)^\};" % name, source, re.M | re.S).group(1)
        blocks[name] = {k: json.loads('"%s"' % v) for k, v in re.findall(r'(\w+): "((?:[^"\\]|\\.)*)"', block)}
    for name in ("alertsFr", "alertsEn"):
        block = re.search(r"^const %s = \{\n(.*?)^\};" % name, source, re.M | re.S).group(1)
        blocks[name] = re.findall(r"^  (\w+): \[", block, re.M)
    return blocks


def test_both_languages_have_the_same_texts():
    texts = _texts()
    assert len(texts["fr"]) > 150 and set(texts["fr"]) == set(texts["en"])
    for key, text in texts["fr"].items():
        assert sorted(re.findall(r"\{\w+\}", text)) == sorted(re.findall(r"\{\w+\}", texts["en"][key])), key


def test_every_text_used_exists_and_every_text_is_used():
    texts, code = _texts()["fr"], "".join(p.read_text(encoding="utf-8") for p in MODULES)
    used = set(re.findall(r'\bt\("(\w+)"\s*[,)]', code))
    assert used <= set(texts), used - set(texts)
    prefixes = ("p_", "in_", "nav_", "err_", "o_", "r_", "t_", "shot_", "res_", "short_", "open_", "plat_bad", "al_title", "map_copies",
                "lv_", "ss_", "st_", "cell_", "chk_", "drift_step", "spike_with")
    unused = {k for k in texts if not re.search(r'"%s"' % k, code) and not k.startswith(prefixes)}
    assert not unused, unused


def test_every_alert_rule_is_explained():
    rules = {r["alert"] for g in yaml.safe_load(RULES.read_text(encoding="utf-8"))["groups"] for r in g["rules"]}
    texts = _texts()
    assert set(texts["alertsFr"]) == set(texts["alertsEn"]) == rules


def test_no_html_is_built_from_text():
    assert {p.name for p in STATIC.glob("*.js")} == {p.name for p in MODULES} | {"i18n.js", "three.js"}
    for path in MODULES:
        assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|\beval\(", path.read_text(encoding="utf-8")), path.name


def test_menu_names_every_page_once():
    source, texts = (STATIC / "app.js").read_text(encoding="utf-8"), _texts()
    menu = re.search(r"^const MENU = (.*?);$", source, re.M | re.S).group(1)
    pages = [name for name in re.findall(r'"([\w-]+)"', menu) if not name.startswith("group_")]
    assert len(pages) == len(set(pages)) == 17
    for page in pages:
        assert re.search(r'(?:^|[{ ,])"?%s"?: (?:\{|tool\()' % re.escape(page), source, re.M), page
        assert "nav_" + page.replace("-", "_") in texts["fr"], page
    code = "".join(p.read_text(encoding="utf-8") for p in MODULES if p.name != "scene.js")  # its "#..." are colours
    assert set(re.findall(r'"#([a-z-]+)(?:\?[^"]*)?"', code)) - {"main"} <= set(pages)


def test_severity_of_each_alert_is_the_one_of_the_rule():
    rules = {r["alert"]: r["labels"]["severity"] for g in yaml.safe_load(RULES.read_text(encoding="utf-8"))["groups"] for r in g["rules"]}
    block = re.search(r"const RULES = \{(.*?)\};", (STATIC / "infrastructure.js").read_text(encoding="utf-8"), re.S).group(1)
    assert dict(re.findall(r'(\w+): "(\w+)"', block)) == rules


def test_waiting_limit_is_the_one_of_the_alert():
    rule = next(r for g in yaml.safe_load(RULES.read_text(encoding="utf-8"))["groups"] for r in g["rules"] if r["alert"] == "ConsumerLagHigh")
    limit = re.search(r"LAG_LIMIT = (\d+);", (STATIC / "core.js").read_text(encoding="utf-8")).group(1)
    assert rule["expr"].strip().endswith("> " + limit)


def test_examples_are_complete_transactions():
    samples = json.loads((STATIC / "samples.json").read_text(encoding="utf-8"))
    assert {s["label"] for s in samples} == {0, 1}
    for sample in samples:
        assert list(sample["features"]) == ["Time"] + ["V%d" % i for i in range(1, 29)] and sample["amount"] >= 0


def test_figures_of_the_models_come_from_the_evidence():
    shown, runs = json.loads((STATIC / "proofs.json").read_text(encoding="utf-8")), REPO_ROOT / "docs" / "evidence" / "runs"
    check = (runs / "SC1-20261224-02" / "logs" / "check-result.txt").read_text(encoding="utf-8")
    poison = shown["poison"]
    assert "issue_fraction %f > max_issue_fraction %f" % (poison["share"], poison["limit"]) in check
    assert "class 1 issue_fraction %f > limit %f" % (poison["fraud_share"], poison["fraud_limit"]) in check
    assert "checked=%d" % poison["rows"] in check and "label issues: %d," % poison["issues"] in check
    logs = runs / "SC2-20261224-03" / "logs"
    evaluation, drift = (json.loads((logs / n).read_text(encoding="utf-8")) for n in ("evaluation.json", "drift-summary.json"))
    for name, values in shown["models"].items():
        assert values == [round(evaluation[k][name], 4) for k in ("champion_metrics", "candidate_metrics")], name
    assert (shown["drift"]["changed"], shown["drift"]["tested"]) == (len(drift["drifted_columns"]), len(drift["columns_tested"]))
    assert shown["drift"]["limit"] == drift["thresholds"]["drift"]["dataset_share"]
    assert dict(shown["drift"]["columns"]) == {name: c["drift_detected"] for name, c in drift["column_results"].items()}
    assert shown["drift"]["p_limit"] == drift["thresholds"]["drift"]["p_value_threshold"]
    assert shown["drift"]["p_values"] == {name: pytest.approx(c["drift_score"], rel=0.01) for name, c in drift["column_results"].items()}
    assert shown["checks"] == [[c["name"], round(c["value"], 4), round(c["threshold"], 4)] for c in evaluation["checks"]]
    assert all(c["passed"] for c in evaluation["checks"])
    load = (logs / "second-release-k6.log").read_text(encoding="utf-8")
    release = shown["release"]
    assert "http_reqs: %d " % release["requests"] in load and "p99=%s" % release["p99_ms"] in load
    assert release["failed"] == 0 and re.search(r"http_req_failed rate: 0$", load, re.M)


def test_replays_come_from_the_evidence():
    shown, runs = json.loads((STATIC / "proofs.json").read_text(encoding="utf-8")), REPO_ROOT / "docs" / "evidence" / "runs"

    def seconds(clock):
        return sum(float(part) * unit for part, unit in zip(clock.split(":"), (3600, 60, 1)))

    def steps(run):
        text = (runs / run / "logs" / "pipeline.log").read_text(encoding="utf-8")
        start = seconds(re.search(r"^(\S+) .*pipeline run", text, re.M).group(1))
        return {name: round(seconds(at) - start, 2) for at, name in re.findall(r"^(\S+) .*Task run '(\w+)-\w+' - Finished in state", text, re.M)}

    lineage = json.loads((runs / "SC1-20261224-02" / "logs" / "lineage.json").read_text(encoding="utf-8"))
    assert [s[:2] for s in shown["poison"]["steps"]] == [[s["name"], s["status"]] for s in lineage["steps"]]
    assert {n: at for n, _, at in shown["poison"]["steps"] if at} == steps("SC1-20261224-02")
    retraining = steps("SC2-20261224-03")
    assert all(retraining[name] == at for name, at in shown["drift"]["steps"]) and len(shown["drift"]["steps"]) == 10
    summary = (runs / "SC3-20261224-08" / "summary.md").read_text(encoding="utf-8")
    without, forecast = shown["spike"]["without"], shown["spike"]["with"]
    for name, run, shape in (("without", "SC3-20261224-06", without), ("with", "SC3-20261224-08", forecast)):
        for key, file in (("rate", "consumed-rate"), ("forecast", "forecast"), ("replicas", "ready-pods"), ("lag", "consumer-lag")):
            with open(runs / run / "csv" / (file + ".csv"), encoding="utf-8", newline="") as handle:
                assert shape[key] == [round(float(r["value"]), 1) for r in csv.DictReader(handle)], (name, key)
        assert shape["max_lag"] == max(shape["lag"])
    assert "| First scale-up after the start | %d s | %d s |" % (without["first"], forecast["first"]) in summary
    assert "| Highest lag | %d messages | %d messages |" % (without["max_lag"], forecast["max_lag"]) in summary
    assert "client side | %s ms | %s ms |" % (without["p99_ms"], forecast["p99_ms"]) in summary
    assert "| Failed requests | %d of %d | %d of %d |" % (without["failed"], without["requests"], forecast["failed"], forecast["requests"]) in summary


def test_deployment_waves_come_from_argo_cd():
    found = {p.stem: int(yaml.safe_load(p.read_text(encoding="utf-8"))["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"])
             for p in (REPO_ROOT / "gitops" / "argocd" / "apps").glob("*.yaml")}
    assert dict(json.loads((STATIC / "proofs.json").read_text(encoding="utf-8"))["apps"]) == found


def test_online_demo_answers_every_call_of_the_interface():
    source = (CONSOLE / "demo" / "demo.js").read_text(encoding="utf-8")
    answered = set(re.search(r"const ROUTES = \{(.*?)\}", source).group(1).replace(" ", "").split(",")) | {"score", "decisions.csv"}
    routes = {r.path[5:] for r in make().app.routes if r.path.startswith("/api/")}
    assert answered == routes


def test_online_demo_is_complete_and_has_no_secret(tmp_path):
    spec = importlib.util.spec_from_file_location("demo_build", CONSOLE / "demo" / "build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.build(tmp_path)
    page = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert page.index("static/demo.js") < page.index("static/app.js") and "Content-Security-Policy" in page
    assert '"/static/' not in page
    assert "unsafe" not in (tmp_path / "_headers").read_text(encoding="utf-8")
    assert {p.name for p in (tmp_path / "static").iterdir()} == {*api.FILES, "demo.js", "record.json"}
    record = json.loads((tmp_path / "static" / "record.json").read_text(encoding="utf-8"))
    assert set(record) == {"recorded", "end", "sample_step", "items", "buckets", "series", "scoring_p99", "services", "base_score", "trees"}
    assert all(record["series"].values()), "a chart of the demonstration would be empty"
    assert len(record["items"]) > 1000 and record["trees"]


# ---------------------------------------------------------------- image
@pytest.mark.live
def test_image_runs_hardened_without_dependencies():
    require_docker()
    image = build_image(CONSOLE, "console")
    port, name = free_port(), "chronosml-test-" + uuid.uuid4().hex[:12]
    command = ["docker", "run", "-d", "--label", TEST_LABEL, "--name", name, "--read-only", "--tmpfs", "/tmp",
               "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true", "--memory", "256m",
               "-p", f"127.0.0.1:{port}:8080"]
    for key, val in {**ENV, "POSTGRES_HOST": "127.0.0.1", "POSTGRES_PORT": "9", "VM_URL": "http://127.0.0.1:9",
                     "INFERENCE_URL": "http://127.0.0.1:9"}.items():
        command += ["-e", f"{key}={val}"]

    def get(path):
        return urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=20).read()

    try:
        started = run(command + [image], timeout=300)
        assert started.returncode == 0, started.stderr
        deadline = time.monotonic() + 60
        while True:
            try:
                assert json.loads(get("/health")) == {"status": "ok"}
                break
            except OSError:
                assert time.monotonic() < deadline, run(["docker", "logs", name], timeout=60).stdout
                time.sleep(0.5)
        body = json.loads(get("/api/status"))
        assert body["database"] is False and body["inference"]["reachable"] is False
        assert b"ChronosML" in get("/")
        assert run(["docker", "exec", name, "id", "-u"], timeout=60).stdout.strip() == "10001"
        assert "test-placeholder" not in run(["docker", "logs", name], timeout=60).stdout
    finally:
        run(["docker", "rm", "-f", name], timeout=120)
