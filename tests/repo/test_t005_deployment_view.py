import re

from tests._lib import contract, paths
from tests._lib import platform as plat

DOC = paths.REPO_ROOT / "docs" / "architecture" / "deployment-view.md"
VOLUMES = ["postgres-data", "redpanda-data", "minio-data", "vm-data", "grafana-data", "models"]


def _text():
    return DOC.read_text(encoding="utf-8")


def _table(headers):
    lines = _text().splitlines()
    for i, line in enumerate(lines):
        if not line.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells != headers:
            continue
        rows = []
        for row in lines[i + 2:]:
            if not row.lstrip().startswith("|"):
                break
            rows.append([c.strip() for c in row.strip().strip("|").split("|")])
        assert rows, headers
        return rows
    raise AssertionError("table not found: %r" % headers)


def test_service_namespace_table_equals_platform():
    rows = _table(["Service", "Namespace", "Kind", "Exposed port"])
    assert len(rows) == len(plat.NAMESPACE_OF)
    assert {r[0]: r[1] for r in rows} == plat.NAMESPACE_OF


def test_contract_services_mapped_with_ports():
    rows = {r[0]: r for r in _table(["Service", "Namespace", "Kind", "Exposed port"])}
    for name, info in contract.services().items():
        assert name in plat.NAMESPACE_OF
        ports = sorted(int(p) for p in re.findall(r"\d+", rows[name][3]))
        assert ports == sorted(info["ports"]), name
    assert set(plat.CUSTOM_SERVICES) <= set(contract.services())


def test_namespaces_are_contract_or_test():
    allowed = set(contract.namespaces()) | {plat.TEST_NAMESPACE}
    assert set(plat.NAMESPACE_OF.values()) <= allowed
    assert set(contract.namespaces()) <= set(plat.NAMESPACE_OF.values())
    assert plat.TEST_NAMESPACE in _text()
    addons = {r[0]: r[1] for r in _table(["Add-on", "Namespace"])}
    assert addons == plat.ADDON_NAMESPACES


def test_budget_table_equals_contract():
    rows = _table(["Service", "CPU limit", "Memory limit"])
    got = {}
    for service, cpu, mem in rows:
        m = re.fullmatch(r"([\d.]+) (MiB|GiB)", mem)
        mib = int(float(m.group(1)) * (1024 if m.group(2) == "GiB" else 1))
        got[re.match(r"[a-z][a-z-]*", service).group(0)] = (float(cpu), mib)
    assert got == dict(contract.resource_budget())
    text = _text()
    assert "8.6 GiB" in text and "16 GB" in text and "Sprint 3" in text
    assert plat.VMALERT_BUDGET == (0.1, 128)
    assert "0.1 CPU / 128 MiB" in text


def test_mermaid_profile_volumes_order():
    text = _text()
    assert re.search(r"^```mermaid\n.+?^```", text, re.M | re.S)
    assert "profile" in text and "`ui`" in text
    for vol in VOLUMES:
        assert vol in text, vol
    assert "bridge network" in text and "`chronosml`" in text
    section = text.split("## 5. Progressive deployment order", 1)[1]
    order = re.findall(r"^\d\. ([\w-]+):", section, re.M)
    assert order == ["data", "app", "obs", "mlops", "add-ons"]
