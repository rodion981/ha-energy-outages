"""Exercise the integration on real Home Assistant Core with a local HTTP fixture."""

import asyncio
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant import auth, bootstrap, loader
from homeassistant.config_entries import SOURCE_USER, ConfigEntries, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.alerts_energy_outages import api
from custom_components.alerts_energy_outages.const import (
    DATA_AREAS,
    DEFAULT_OPERATOR,
    DOMAIN,
    SCHEDULE_TIME_ZONE,
)

INTEGRATION = Path(__file__).resolve().parents[1] / "custom_components" / DOMAIN
SCHEDULE_PATH = "/source-registry/areas/kyiv/shutdowns"


async def smoke_test(config_dir: str) -> None:
    """Load, configure, reload, and unload against the installed HA version."""
    components = Path(config_dir) / "custom_components"
    components.mkdir()
    (components / DOMAIN).symlink_to(INTEGRATION, target_is_directory=True)
    hass = HomeAssistant(config_dir)
    loader.async_setup(hass)
    hass.config.skip_pip = True
    hass.config_entries = ConfigEntries(hass, {})
    calls: Counter[str] = Counter()
    today = dt_util.now(SCHEDULE_TIME_ZONE).date().isoformat()
    responses = {
        "/atus": [
            {
                "katottg": "UA80000000000093317",
                "slug": "kyiv",
                "name": "Kyiv",
                "category": "K",
                "level": 1,
            }
        ],
        "/source-registry/areas/kyiv/suppliers": [
            {"areaSlug": "kyiv", "slug": DEFAULT_OPERATOR, "supplierName": "Fixture"}
        ],
        SCHEDULE_PATH: [
            {
                "initiator": DEFAULT_OPERATOR,
                "queue": queue,
                "today": [0] * 24,
                "today_date": today,
                "today_status": "NoShutdowns",
            }
            for queue in ("2.1", "2.2")
        ],
    }

    async def respond(request: web.Request) -> web.Response:
        calls[request.path] += 1
        assert request.headers.get("Authorization") == "Bearer fixture"
        return web.json_response(responses[request.path])

    app = web.Application()
    app.router.add_get("/{path:.*}", respond)
    async with TestServer(app) as server:
        with (
            patch.object(api, "API_BASE_URL", str(server.make_url("/")).rstrip("/")),
            patch.object(api, "API_KEY", "fixture"),
        ):
            try:
                assert await bootstrap.async_load_base_functionality(hass) is not False
                assert await async_setup_component(hass, "homeassistant", {})
                hass.auth = await auth.auth_manager_from_config(
                    hass, [{"type": "homeassistant"}], []
                )
                assert await async_setup_component(hass, "network", {})

                async def add_queue(queue: str):
                    flow = await hass.config_entries.flow.async_init(
                        DOMAIN, context={"source": SOURCE_USER}
                    )
                    for data in (
                        {"area": "kyiv"},
                        {"operator": DEFAULT_OPERATOR},
                        {"queue": queue},
                    ):
                        flow = await hass.config_entries.flow.async_configure(
                            flow["flow_id"], data
                        )
                    entry = flow["result"]
                    await hass.async_block_till_done()
                    assert entry.state is ConfigEntryState.LOADED
                    return entry

                first = await add_queue("2.1")
                second = await add_queue("2.2")
                source = first.runtime_data.source
                assert second.runtime_data.source is source
                assert first.entry_id not in hass.data[DOMAIN]
                assert second.entry_id not in hass.data[DOMAIN]
                registry = er.async_get(hass)

                def registered_ids() -> set[str]:
                    return {
                        entry.entity_id
                        for entry in er.async_entries_for_config_entry(
                            registry, first.entry_id
                        )
                    }

                entity_ids = registered_ids()
                assert {entity.split(".")[0] for entity in entity_ids} == {
                    "sensor",
                    "binary_sensor",
                    "event",
                    "calendar",
                }
                assert calls[SCHEDULE_PATH] == 1
                assert await hass.config_entries.async_reload(first.entry_id)
                await hass.async_block_till_done()
                assert first.runtime_data.source is source
                assert await hass.config_entries.async_unload(second.entry_id)
                assert not hasattr(second, "runtime_data")
                assert first.state is ConfigEntryState.LOADED
                assert registered_ids() == entity_ids
                assert all(hass.states.get(entity_id) for entity_id in entity_ids)
                assert await hass.config_entries.async_unload(first.entry_id)
                assert not hasattr(first, "runtime_data")
                assert not hass.data[DOMAIN][DATA_AREAS]
                assert calls[SCHEDULE_PATH] == 1
            finally:
                await hass.async_stop()


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        asyncio.run(smoke_test(directory))
    print("Home Assistant compatibility smoke test passed")
