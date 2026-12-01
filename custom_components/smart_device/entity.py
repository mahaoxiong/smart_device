"""实体基类与设备信息。"""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, MODEL, MODEL_ACCOUNT
from .coordinator import SmartDeviceCoordinator


def account_device_info(account_id: str, account_title: str) -> DeviceInfo:
    """账号级设备信息。

    各设备的实体通过 ``via_device`` 挂到它下面，账号维度的信息（用户 ID）
    只在它身上出现一次，不会在每个设备上重复。
    """
    return DeviceInfo(
        identifiers={(DOMAIN, account_id)},
        name=account_title,
        manufacturer=MANUFACTURER,
        model=MODEL_ACCOUNT,
        entry_type=DeviceEntryType.SERVICE,
    )


class SmartDeviceEntity(CoordinatorEntity[SmartDeviceCoordinator]):
    """闪优物联实体基类，统一设备注册信息。"""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SmartDeviceCoordinator,
        device_id: str,
        device_name: str,
        account_id: str,
    ) -> None:
        """初始化实体。

        Args:
            coordinator: 该设备专属的协调器。
            device_id: 设备 mcuid。
            device_name: 设备名，取自账号下的设备列表。
            account_id: 账号标识，用于把设备挂到账号设备下。
        """
        super().__init__(coordinator)
        self._device_id = device_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            name=device_name,
            manufacturer=MANUFACTURER,
            model=MODEL,
            via_device=(DOMAIN, account_id),
        )
