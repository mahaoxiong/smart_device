"""诊断传感器平台。

只暴露诊断信息。认证凭据（BpeSessionId）刻意不在此暴露——
原实现把它做成了实体状态，等于把会话令牌公开到状态机。

设备级传感器（设备 ID、最后更新）挂在各自设备上；账号级的用户 ID 只挂在
账号设备上，不在每个设备上重复。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import SmartDeviceAPI
from .const import DOMAIN
from .coordinator import SmartDeviceCoordinator
from .entity import SmartDeviceEntity, account_device_info
from .runtime import SmartDeviceRuntimeData

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class SmartDeviceSensorDescription(SensorEntityDescription):
    """附带取值函数的传感器描述。"""

    value_fn: Callable[[SmartDeviceCoordinator], str | datetime | None]
    always_available: bool = False
    # 每轮轮询都会变值的实体默认关闭，避免把活动日志刷满。
    enabled_by_default: bool = True


DEVICE_SENSORS: tuple[SmartDeviceSensorDescription, ...] = (
    SmartDeviceSensorDescription(
        key="device_id",
        translation_key="device_id",
        icon="mdi:devices",
        entity_category=EntityCategory.DIAGNOSTIC,
        always_available=True,
        value_fn=lambda coordinator: coordinator.device_id,
    ),
    SmartDeviceSensorDescription(
        key="last_update",
        translation_key="last_update",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        # 值就是上一次轮询时间，每轮必变。默认关闭，需要排障时再手动启用。
        enabled_by_default=False,
        value_fn=lambda coordinator: coordinator.last_success_time,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """为账号下每个设备建诊断传感器，再补一个账号级传感器。"""
    runtime: SmartDeviceRuntimeData = entry.runtime_data

    entities: list[SensorEntity] = [
        SmartDeviceSensor(
            coordinator=coordinator,
            device_id=device_id,
            device_name=coordinator.device_name,
            account_id=runtime.account_id,
            description=description,
        )
        for device_id, coordinator in runtime.coordinators.items()
        for description in DEVICE_SENSORS
    ]
    entities.append(
        SmartDeviceAccountSensor(
            api=runtime.api,
            account_id=runtime.account_id,
            account_title=entry.title,
        )
    )

    async_add_entities(entities)


class SmartDeviceSensor(SmartDeviceEntity, SensorEntity):
    """设备级诊断传感器。"""

    entity_description: SmartDeviceSensorDescription

    def __init__(
        self,
        coordinator: SmartDeviceCoordinator,
        device_id: str,
        device_name: str,
        account_id: str,
        description: SmartDeviceSensorDescription,
    ) -> None:
        """初始化传感器。"""
        super().__init__(coordinator, device_id, device_name, account_id)
        self.entity_description = description
        self._attr_unique_id = f"{DOMAIN}_{device_id}_{description.key}"
        self._attr_entity_registry_enabled_default = description.enabled_by_default

    @property
    def available(self) -> bool:
        """静态诊断信息在设备离线时也应保持可读。"""
        if self.entity_description.always_available:
            return True
        return super().available

    @property
    def native_value(self) -> str | datetime | None:
        """返回传感器取值。"""
        return self.entity_description.value_fn(self.coordinator)


class SmartDeviceAccountSensor(SensorEntity):
    """账号级诊断传感器。

    用户 ID 在账号生命周期内不变，因此不挂在协调器上，也不参与轮询。
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "user_id"
    _attr_icon = "mdi:account"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        api: SmartDeviceAPI,
        account_id: str,
        account_title: str,
    ) -> None:
        """初始化账号传感器。"""
        self._attr_unique_id = f"{DOMAIN}_{account_id}_user_id"
        self._attr_device_info = account_device_info(account_id, account_title)
        self._user_id = api.user_id

    @property
    def native_value(self) -> str | None:
        """返回账号 userid。"""
        return self._user_id
