"""诊断信息导出。

「上一次成功轮询时间」这类每轮必变的数据放在这里，而不是做成实体——
做成实体等于每 30 秒往活动日志里写一条记录。

凭据一律不导出：密码与手机号脱敏，`BpeSessionId` 只给出是否存在。
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .runtime import SmartDeviceRuntimeData

TO_REDACT = {"username", "password", "title"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """返回账号与各设备的运行状态。"""
    runtime: SmartDeviceRuntimeData = entry.runtime_data

    devices: dict[str, Any] = {}
    for device_id, coordinator in runtime.coordinators.items():
        devices[device_id] = {
            "name": coordinator.device_name,
            "state": coordinator.data,
            "available": coordinator.last_update_success,
            "last_success_time": coordinator.last_success_time,
            "last_exception": (
                repr(coordinator.last_exception)
                if coordinator.last_exception is not None
                else None
            ),
        }

    entry_info = {
        # title 就是账号手机号，同样按凭据处理
        "title": entry.title,
        "entry_version": entry.version,
        "data": async_redact_data(dict(entry.data), TO_REDACT),
    }

    return {
        "entry": async_redact_data(entry_info, TO_REDACT),
        "account": {
            "user_id": runtime.api.user_id,
            # 会话 ID 属于凭据，只暴露是否存在
            "session_active": runtime.api.bpe_session_id is not None,
        },
        "device_count": len(devices),
        "devices": devices,
    }
