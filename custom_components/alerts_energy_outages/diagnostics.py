"""Diagnostics without exporting the full third-party response."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .coordinator import AlertsEnergyConfigEntry
from .schedule import normalize_day, schedule_day_status
from .source import emergency_notices, source_checked_at


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: AlertsEnergyConfigEntry
) -> dict[str, Any]:
    """Expose only update health and public schedule metadata."""
    if not hasattr(entry, "runtime_data"):
        return {"error": "entry_not_loaded"}
    coordinator = entry.runtime_data
    data = coordinator.data or {}
    notices = emergency_notices(data)
    result: dict[str, Any] = {
        "area": coordinator.area,
        "data_status": coordinator.data_status,
        "last_successful_update": (
            coordinator.last_successful_update.isoformat()
            if coordinator.last_successful_update
            else None
        ),
        "last_update_success": coordinator.last_update_success,
        "data_is_cached": coordinator.data_is_cached,
        "operator": entry.data["operator"],
        "queue": entry.data["queue"],
        "emergency_notices": {
            "warning": notices.warning,
            "announcements": list(notices.notices),
            "address_specific": False,
        },
        "days": {
            day: {
                "status": schedule_day_status(data, day),
                "date": data.get(f"{day}Date"),
                "source_status": data.get(f"{day}Status"),
                "checked_at": checked.isoformat()
                if (checked := source_checked_at(data, day))
                else None,
                "outage_type": normalize_day(data, day).outage_type
                if schedule_day_status(data, day) == "published"
                else None,
            }
            for day in ("today", "tomorrow")
        },
    }
    if error := coordinator.source.api_error:
        now = dt_util.utcnow()
        delay = coordinator.source.retry_delay
        result["api_error"] = {
            "error_code": error.code,
            "http_status": error.http_status,
            "deferred": error.deferred,
            "retry_not_before": (now + timedelta(seconds=delay)).isoformat()
            if delay
            else None,
        }
    return result
