#!/usr/bin/env python3
"""对集成做静态自检。

覆盖范围：语法编译、跨模块相对导入、JSON 合法性、manifest 必填项、
品牌资源、许可证、翻译键一致性、常量自洽、历史残留。

用法::

    python script/check_integration.py

不依赖 Home Assistant，可在 CI 的裸 Python 环境直接运行。路径全部相对仓库
根目录推导，不要写死本机绝对路径。
"""

from __future__ import annotations

import ast
import importlib.util
import json
import py_compile
import struct
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BASE = ROOT / "custom_components" / "smart_device"

errors: list[str] = []
notes: list[str] = []


def top_level_names(path: Path) -> set[str]:
    """收集模块顶层可被相对导入的符号名。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
    return names


def flatten(obj: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """把嵌套字典摊平成点号键，便于比较翻译结构。"""
    out: dict[str, Any] = {}
    for key, value in obj.items():
        path_key = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            out.update(flatten(value, path_key))
        else:
            out[path_key] = value
    return out


def load_const() -> Any:
    """直接加载 const.py。该模块只依赖标准库，可在裸环境执行。"""
    spec = importlib.util.spec_from_file_location("_smart_device_const", BASE / "const.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载 const.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_syntax(py_files: list[Path]) -> None:
    """1. 语法编译。"""
    for py in py_files:
        try:
            py_compile.compile(str(py), doraise=True)
        except py_compile.PyCompileError as exc:
            errors.append(f"[语法] {py.name}: {exc}")


def check_relative_imports(py_files: list[Path]) -> None:
    """2. 跨模块相对导入的符号是否存在。"""
    modules = {p.stem: top_level_names(p) for p in py_files}
    for py in py_files:
        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.ImportFrom) and node.level == 1 and node.module):
                continue
            if node.module not in modules:
                errors.append(f"[导入] {py.name}: 找不到同级模块 .{node.module}")
                continue
            for alias in node.names:
                if alias.name != "*" and alias.name not in modules[node.module]:
                    errors.append(f"[导入] {py.name}: .{node.module} 未导出 {alias.name}")


def check_json() -> list[Path]:
    """3. JSON 合法性。"""
    json_files = (
        list(BASE.glob("*.json"))
        + list((BASE / "translations").glob("*.json"))
        + [ROOT / "hacs.json"]
    )
    for js in json_files:
        if not js.exists():
            errors.append(f"[JSON] 缺少文件 {js.relative_to(ROOT)}")
            continue
        try:
            json.loads(js.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"[JSON] {js.name}: {exc}")
    return json_files


def check_manifest() -> dict[str, Any]:
    """4. manifest 必填字段与键顺序（hassfest 要求）。"""
    manifest: dict[str, Any] = json.loads(
        (BASE / "manifest.json").read_text(encoding="utf-8")
    )
    for field in (
        "domain",
        "name",
        "version",
        "documentation",
        "issue_tracker",
        "codeowners",
        "config_flow",
        "iot_class",
    ):
        if field not in manifest:
            errors.append(f"[manifest] 缺少字段 {field}")
    if not manifest.get("codeowners"):
        errors.append("[manifest] codeowners 为空，HACS 会判定无效")
    if manifest.get("domain") != BASE.name:
        errors.append("[manifest] domain 与目录名不一致")

    # hassfest: 前两个键必须是 domain、name，其余按字母序。
    keys = list(manifest)
    if keys[:2] != ["domain", "name"]:
        errors.append(f"[manifest] 前两个键必须是 domain、name，当前 {keys[:2]}")
    rest = keys[2:]
    if rest != sorted(rest):
        errors.append(f"[manifest] 键顺序需按字母序，当前 {rest}")
    return manifest


def check_assets() -> None:
    """5. 品牌资源与许可证。"""
    icon = BASE / "brand" / "icon.png"
    if not icon.exists():
        errors.append("[brand] 缺少 brand/icon.png")
        return

    raw = icon.read_bytes()
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        errors.append("[brand] brand/icon.png 不是合法 PNG")
        return

    # hassfest 要求品牌图标为 256x256；直接读 IHDR，避免依赖 Pillow。
    width, height = struct.unpack(">II", raw[16:24])
    if (width, height) != (256, 256):
        errors.append(f"[brand] brand/icon.png 必须是 256x256，当前 {width}x{height}")

    if not (ROOT / "LICENSE").exists():
        errors.append("[license] 缺少 LICENSE")


def check_translations(strings: dict[str, Any]) -> None:
    """6. strings.json 与各语言翻译键一致。"""
    for lang in ("en", "zh-Hans"):
        path = BASE / "translations" / f"{lang}.json"
        if not path.exists():
            errors.append(f"[翻译] 缺少 translations/{lang}.json")
            continue
        trans = json.loads(path.read_text(encoding="utf-8"))
        missing = set(flatten(strings)) - set(flatten(trans))
        extra = set(flatten(trans)) - set(flatten(strings))
        if missing:
            errors.append(f"[翻译] {lang} 缺少键: {sorted(missing)}")
        if extra:
            errors.append(f"[翻译] {lang} 多余键: {sorted(extra)}")


def check_sensor_keys(strings: dict[str, Any]) -> None:
    """7. 传感器的 translation_key 是否有对应实体翻译。

    两种写法都要认：``SmartDeviceSensorDescription(translation_key=...)``
    与实体类上的 ``_attr_translation_key = "..."``。
    """
    tree = ast.parse((BASE / "sensor.py").read_text(encoding="utf-8"))
    sensor_keys: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and getattr(node.func, "id", "") == "SmartDeviceSensorDescription"
        ):
            for kw in node.keywords:
                if kw.arg == "translation_key" and isinstance(kw.value, ast.Constant):
                    sensor_keys.add(kw.value.value)
        elif (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
            and any(
                isinstance(target, ast.Name) and target.id == "_attr_translation_key"
                for target in node.targets
            )
        ):
            sensor_keys.add(node.value.value)

    declared = set(strings.get("entity", {}).get("sensor", {}))
    if sensor_keys - declared:
        errors.append(f"[翻译] sensor 缺少实体翻译: {sorted(sensor_keys - declared)}")
    if declared - sensor_keys:
        notes.append(f"翻译中存在未被使用的 sensor 键: {sorted(declared - sensor_keys)}")


def check_const_budget() -> None:
    """8. 状态确认超时必须覆盖全部重试，否则重试次数形同虚设。"""
    const = load_const()
    budget = const.STATE_CHECK_RETRIES * (const.STATE_CHECK_DELAY + const.DEFAULT_TIMEOUT)
    if const.STATE_CHECK_TIMEOUT < budget:
        errors.append(
            f"[常量] STATE_CHECK_TIMEOUT({const.STATE_CHECK_TIMEOUT}s) "
            f"覆盖不了最坏情况 {budget}s，后几次状态确认会被提前砍断"
        )
    if const.UPDATE_INTERVAL.total_seconds() <= 0:
        errors.append("[常量] UPDATE_INTERVAL 必须为正")


def check_residue(py_files: list[Path]) -> None:
    """9. 历史残留：明文关闭校验、已删除的缓存实现。"""
    for py in py_files:
        text = py.read_text(encoding="utf-8")
        if "ssl=False" in text:
            errors.append(f"[安全] {py.name} 仍存在 ssl=False")
        for removed in ("_status_cache", ".device_status", "force_refresh"):
            if removed in text:
                errors.append(f"[残留] {py.name} 仍引用已删除的 {removed.lstrip('.')}")


def main() -> int:
    """依次执行全部检查，返回进程退出码。"""
    if not BASE.is_dir():
        print(f"找不到集成目录: {BASE}")
        return 1

    py_files = sorted(BASE.glob("*.py"))

    check_syntax(py_files)
    check_relative_imports(py_files)
    json_files = check_json()
    check_manifest()
    check_assets()
    strings: dict[str, Any] = json.loads(
        (BASE / "strings.json").read_text(encoding="utf-8")
    )
    check_translations(strings)
    check_sensor_keys(strings)
    check_const_budget()
    check_residue(py_files)

    print(f"检查文件: {len(py_files)} 个 Python, {len(json_files)} 个 JSON")
    print()
    if errors:
        print("发现问题:")
        for item in errors:
            print("  -", item)
    else:
        print("全部检查通过")
    if notes:
        print()
        print("提示:")
        for item in notes:
            print("  -", item)

    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
