"""pytest plugin loaded only by run_test. Record runner outcomes independently of stdout."""

import json
import os
from pathlib import Path


def pytest_collection_modifyitems(config, items):
    """A pytest selector can expand to several parameterizations. Execute only the requested one."""
    target = os.environ["AGENT_PYTEST_NODE"]
    deselected = [item for item in items if item.nodeid != target]
    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = [item for item in items if item.nodeid == target]


def _record(entry):
    with Path(os.environ["AGENT_PYTEST_REPORT"]).open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def pytest_collectreport(report):
    if report.failed:
        _record({"phase": "collect", "nodeid": report.nodeid, "outcome": "failed"})


def pytest_runtest_logreport(report):
    _record(
        {
            "nodeid": report.nodeid,
            "phase": report.when,
            "outcome": report.outcome,
            "xfail": hasattr(report, "wasxfail"),
        }
    )
