"""运行时对象容器。"""

from __future__ import annotations

from dataclasses import dataclass

from .api import SmartDeviceAPI
from .coordinator import SmartDeviceCoordinator


@dataclass
class SmartDeviceRuntimeData:
    """挂在 config entry 上的运行时对象。

    一个配置条目对应一个闪优物联账号，账号下可能有多个设备，每个设备
    一个协调器；``account_id`` 是账号标识，用于把各设备挂到账号设备下。
    """

    api: SmartDeviceAPI
    account_id: str
    coordinators: dict[str, SmartDeviceCoordinator]
