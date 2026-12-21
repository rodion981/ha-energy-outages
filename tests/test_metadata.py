"""Published metadata and translation consistency."""

import json
from importlib import import_module
from pathlib import Path


def test_version_and_minimum():
    manifest = json.loads(
        Path("custom_components/alerts_energy_outages/manifest.json").read_text()
    )
    hacs = json.loads(Path("hacs.json").read_text())
    assert manifest["domain"] == "alerts_energy_outages"
    assert manifest["version"] == "2.8.0-rc.1"
    assert hacs["homeassistant"] == "2024.6.0"


def test_read_only_platforms_declare_parallel_updates():
    for platform in ("sensor", "binary_sensor", "event", "calendar"):
        module = import_module(f"custom_components.alerts_energy_outages.{platform}")
        assert module.PARALLEL_UPDATES == 0
