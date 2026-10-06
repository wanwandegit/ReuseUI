"""DevEco Studio SDK & toolchain auto-derivation.

Given a DEVECO_HOME path, derive SDK paths, versions, and toolchain
locations by reading DevEco Studio's well-known config files.

Derivation chain:
  1. <DEVECO_HOME>/product-info.json  →  dataDirectoryName
  2. %APPDATA%/Huawei/<dataDirName>/options/other.xml  →  SDK paths
  3. <DEVECO_HOME>/sdk/default/  →  bundled SDK (fallback)
  4. <DEVECO_HOME>/tools/  →  toolchains (ohpm, hvigor, node)
"""

from __future__ import annotations

import json
import logging
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class DevEcoInfo:
    ide_home: Path
    ide_version: str
    oh_sdk_path: Path
    oh_sdk_version: str = ""
    arkuix_sdk_path: Path | None = None
    ohpm_path: Path | None = None
    hvigor_path: Path | None = None
    node_path: Path | None = None


def discover_from_deveco_home(deveco_home: str | Path) -> DevEcoInfo:
    """Derive SDK/toolchain info from a given DEVECO_HOME path.

    Raises ValueError if the path is invalid.
    """
    ide_home = Path(deveco_home)
    if not ide_home.is_dir():
        raise ValueError(f"DEVECO_HOME does not exist: {ide_home}")

    # IDE version & dataDirectoryName from product-info.json
    ide_version, data_dir_name = _read_ide_info(ide_home)

    # SDK paths from other.xml, fallback to bundled
    oh_sdk_path, arkuix_sdk_path = _find_sdk_paths(data_dir_name, ide_home)
    oh_sdk_version = _read_sdk_version(oh_sdk_path)

    # Toolchains
    tools = _find_toolchains(ide_home)

    info = DevEcoInfo(
        ide_home=ide_home,
        ide_version=ide_version,
        oh_sdk_path=oh_sdk_path,
        oh_sdk_version=oh_sdk_version,
        arkuix_sdk_path=arkuix_sdk_path,
        ohpm_path=tools.get("ohpm"),
        hvigor_path=tools.get("hvigor"),
        node_path=tools.get("node"),
    )

    logger.info(
        "DevEco: v%s | OH SDK: %s (API %s)",
        info.ide_version,
        info.oh_sdk_path,
        info.oh_sdk_version,
    )
    return info


def _read_ide_info(ide_home: Path) -> tuple[str, str]:
    """Read version and dataDirectoryName from product-info.json."""
    pif = ide_home / "product-info.json"
    if not pif.is_file():
        raise ValueError(f"product-info.json not found in {ide_home}")

    try:
        data = json.loads(pif.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        raise ValueError(f"Failed to parse product-info.json: {e}") from e

    version = data.get("version", "unknown")
    data_dir_name = data.get("dataDirectoryName", "")
    if not data_dir_name:
        raise ValueError(f"product-info.json missing dataDirectoryName")

    return version, data_dir_name


def _find_sdk_paths(data_dir_name: str, ide_home: Path) -> tuple[Path, Path | None]:
    """Find SDK paths from other.xml PropertyService, fallback to bundled."""
    app_data = os.environ.get("APPDATA")
    if app_data:
        oh_sdk, arkuix_sdk = _read_sdk_from_other_xml(app_data, data_dir_name)
        if oh_sdk is not None:
            return oh_sdk, arkuix_sdk

    bundled = ide_home / "sdk" / "default"
    if bundled.is_dir():
        logger.info("Using bundled SDK at %s", bundled)
        return bundled, None

    logger.warning("No SDK path found, using default location")
    return ide_home / "sdk" / "default", None


def _read_sdk_from_other_xml(
    app_data: str, data_dir_name: str
) -> tuple[Path | None, Path | None]:
    """Parse other.xml PropertyService for SDK locations."""
    other_xml = Path(app_data) / "Huawei" / data_dir_name / "options" / "other.xml"
    if not other_xml.is_file():
        return None, None

    try:
        tree = ET.parse(str(other_xml))
    except ET.ParseError:
        logger.warning("Failed to parse %s", other_xml)
        return None, None

    root = tree.getroot()
    for component in root.iter("component"):
        if component.get("name") != "PropertyService":
            continue

        props: dict = {}
        # Structure A: the SDK path lives in a
        # <property name="property" value="JSON"> child element
        for prop in component.iter("property"):
            if prop.get("name") == "property":
                value = prop.get("value", "")
                if not value:
                    continue
                try:
                    props = json.loads(value)
                except json.JSONDecodeError:
                    continue
                break
        # Structure B: the SDK path is in the component's text, a whole JSON blob
        # whose keyToString holds oh.sdk.location
        if not props and component.text:
            try:
                data = json.loads(component.text)
                props = data.get("keyToString") or data
            except json.JSONDecodeError:
                pass

        oh_loc = props.get("oh.sdk.location")
        arkuix_loc = props.get("arkuix.sdk.location")
        oh_path = Path(oh_loc) if oh_loc else None
        arkuix_path = Path(arkuix_loc) if arkuix_loc else None

        if oh_path and oh_path.is_dir():
            return oh_path, arkuix_path
        if oh_path:
            logger.warning(
                "oh.sdk.location=%s from other.xml does not exist", oh_loc
            )

    return None, None


def _read_sdk_version(sdk_path: Path) -> str:
    """Read SDK version from sdk-pkg.json / oh-uni-package.json.

    The version file may sit at the SDK root (bundled SDK) or under a
    <version>/ets/ subdirectory (standalone SDK, for example
    D:/OpenHarmony/Sdk/20/ets/oh-uni-package.json). Returns apiVersion (such as
    "24" or "20"), or an empty string when nothing is readable.

    An SDK root can hold several version subdirectories (18/, 20/, 23/); take the
    largest readable version, since iterdir order is not stable.
    """
    candidates = [sdk_path / "sdk-pkg.json", sdk_path / "oh-uni-package.json"]
    # Standalone SDK: <root>/<version>/ets/oh-uni-package.json
    version_dirs = sorted(
        (d for d in sdk_path.iterdir() if d.is_dir() and d.name.isdigit()),
        key=lambda d: int(d.name), reverse=True,  # descending, highest version first
    )
    for d in version_dirs:
        candidates.append(d / "ets" / "oh-uni-package.json")
    for vfile in candidates:
        if not vfile.is_file():
            continue
        try:
            data = json.loads(vfile.read_text(encoding="utf-8"))
            data_block = data.get("data", data)  # sdk-pkg nests under data.*, oh-uni is top level
            version = data_block.get("apiVersion") or data_block.get("version")
            if version:
                return str(version)
        except (json.JSONDecodeError, OSError):
            pass
    return ""


def _find_toolchains(ide_home: Path) -> dict[str, Path | None]:
    """Locate toolchain executables under <IDE_HOME>/tools/."""
    tools_dir = ide_home / "tools"
    if not tools_dir.is_dir():
        return {"ohpm": None, "hvigor": None, "node": None}

    return {
        "ohpm": _find_exec(tools_dir / "ohpm" / "bin", "ohpm"),
        "hvigor": _find_exec(tools_dir / "hvigor" / "bin", "hvigorw"),
        "node": _find_exec(tools_dir / "node", "node"),
    }


def _find_exec(directory: Path, name: str) -> Path | None:
    """Find an executable, trying .bat/.exe suffixes on Windows."""
    candidates = [directory / name]
    if os.name == "nt":
        candidates.extend([directory / f"{name}.bat", directory / f"{name}.exe"])

    for c in candidates:
        if c.is_file():
            return c
    return None
