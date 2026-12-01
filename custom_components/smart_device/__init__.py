"""闪优物联集成入口。

只负责生命周期编排：构造 API、登录、拉设备列表、为每个设备建协调器、
首轮刷新、转发平台。所有协议细节在 api.py，轮询逻辑在 coordinator.py。

一个配置条目对应一个账号，账号下的全部设备由同一个条目接管。
"""

from __future__ import annotations

import asyncio
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryError,
    ConfigEntryNotReady,
)
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import CannotConnect, InvalidAuth, SmartDeviceAPI
from .const import DOMAIN
from .coordinator import SmartDeviceCoordinator
from .runtime import SmartDeviceRuntimeData

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.SWITCH]


def _guard_duplicate_account(
    hass: HomeAssistant,
    entry: ConfigEntry,
    username: str,
) -> None:
    """同一账号只允许一个条目接管设备。

    v1 时代一个设备一个条目，升级后这些条目会指向同一账号。若都放行，
    实体的 unique_id 会重复、设备也会被重复轮询，因此只保留 entry_id
    最小的那条，其余给出可操作的提示。
    """
    siblings = [
        other
        for other in hass.config_entries.async_entries(DOMAIN)
        if other.entry_id != entry.entry_id
        and other.data.get(CONF_USERNAME) == username
    ]
    if not siblings:
        return

    owner = min([entry, *siblings], key=lambda item: item.entry_id)
    if owner.entry_id != entry.entry_id:
        raise ConfigEntryError(
            "该账号已由另一个配置条目管理，请删除这个重复条目"
        )


def _async_remove_legacy_entities(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """清理已下线的实体，避免在实体列表里留下永久不可用的孤儿。

    1.2.2 之前「最后更新」被做成了时间戳传感器，取值就是上一次轮询时间，
    每轮必变，会持续往活动日志里写记录。该信息现已改由诊断信息提供。
    """
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.domain != "sensor":
            continue
        if (entity.unique_id or "").endswith("_last_update"):
            _LOGGER.debug("移除已下线的实体 %s", entity.entity_id)
            registry.async_remove(entity.entity_id)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """把 v1（一个设备一个条目）升级为 v2（一个账号一个条目）。"""
    if entry.version == 2:
        return True
    if entry.version > 2:
        _LOGGER.error(
            "条目 %s 的版本 %s 高于当前集成支持的版本，无法迁移",
            entry.entry_id,
            entry.version,
        )
        return False

    username = entry.data.get(CONF_USERNAME)
    password = entry.data.get(CONF_PASSWORD)
    if not username or not password:
        _LOGGER.error("条目 %s 缺少账号信息，无法迁移", entry.entry_id)
        return False

    # 同一账号可能已经存在多条旧条目，unique_id 冲突时保留原值，
    # 由 _guard_duplicate_account 兜底，避免写入重复的唯一标识。
    taken = {
        other.unique_id
        for other in hass.config_entries.async_entries(DOMAIN)
        if other.entry_id != entry.entry_id
    }
    unique_id = username if username not in taken else entry.unique_id

    hass.config_entries.async_update_entry(
        entry,
        data={CONF_USERNAME: username, CONF_PASSWORD: password},
        title=username,
        unique_id=unique_id,
        version=2,
    )
    _LOGGER.info("条目 %s 已迁移为账号级配置（%s）", entry.entry_id, username)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """设置一个账号级配置条目。"""
    username: str = entry.data[CONF_USERNAME]
    _guard_duplicate_account(hass, entry, username)

    api = SmartDeviceAPI(
        session=async_get_clientsession(hass),
        username=username,
        password=entry.data[CONF_PASSWORD],
    )

    try:
        await api.async_login()
        devices = await api.async_get_devices()
    except InvalidAuth as err:
        # 凭据问题需要用户介入，走重新认证流程。
        raise ConfigEntryAuthFailed(str(err)) from err
    except CannotConnect as err:
        # 网络问题由 HA 自动退避重试。
        raise ConfigEntryNotReady(str(err)) from err

    coordinators: dict[str, SmartDeviceCoordinator] = {}
    for device in devices:
        device_id = device.get("mcuid")
        if not device_id:
            _LOGGER.warning("跳过缺少 mcuid 的设备条目: %s", device)
            continue
        coordinators[device_id] = SmartDeviceCoordinator(
            hass=hass,
            api=api,
            device_id=device_id,
            name=device.get("mcuname") or device_id,
        )

    if not coordinators:
        raise ConfigEntryNotReady("账号下没有可用的设备")

    # 逐设备刷新：单台设备离线不应让整个账号接入失败，
    # 失败的设备由实体可用性体现，等下一轮轮询自然恢复。
    await asyncio.gather(*(item.async_refresh() for item in coordinators.values()))

    entry.runtime_data = SmartDeviceRuntimeData(
        api=api,
        account_id=username,
        coordinators=coordinators,
    )

    # 凭据或配置变更后重新加载，否则集成实例仍持有旧的密码。
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))

    _async_remove_legacy_entities(hass, entry)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """配置条目被修改后重新加载。"""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """卸载一个配置条目。"""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
