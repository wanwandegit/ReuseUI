"""Tests for sdk_discovery — derive SDK/toolchain from DEVECO_HOME."""

from __future__ import annotations

import json
import os
import textwrap
from pathlib import Path
from unittest.mock import patch

import pytest

from src.utils.sdk_discovery import (
    DevEcoInfo,
    _find_exec,
    _find_sdk_paths,
    _find_toolchains,
    _read_ide_info,
    _read_sdk_from_other_xml,
    _read_sdk_version,
    discover_from_deveco_home,
)


def _write_product_info(ide_dir: Path, version: str = "6.1.1", data_dir_name: str = "DevEcoStudio6.1"):
    ide_dir.mkdir(parents=True, exist_ok=True)
    data = {
        "name": "DevEco Studio",
        "version": version,
        "buildNumber": "243.24978.46.36.611290",
        "productCode": "DS",
        "dataDirectoryName": data_dir_name,
    }
    (ide_dir / "product-info.json").write_text(json.dumps(data), encoding="utf-8")


def _write_other_xml(roaming: Path, data_dir_name: str, oh_sdk: str | None, arkuix_sdk: str | None):
    opts_dir = roaming / "Huawei" / data_dir_name / "options"
    opts_dir.mkdir(parents=True, exist_ok=True)
    props = {}
    if oh_sdk:
        props["oh.sdk.location"] = oh_sdk
    if arkuix_sdk:
        props["arkuix.sdk.location"] = arkuix_sdk
    xml_content = textwrap.dedent(f"""\
        <application>
          <component name="PropertyService">
            <property name="property" value='{json.dumps(props)}' />
          </component>
        </application>
    """)
    (opts_dir / "other.xml").write_text(xml_content, encoding="utf-8")


class TestDiscoverFromDevecoHome:
    def test_full_derivation(self, tmp_path):
        ide_home = tmp_path / "DevEco"
        oh_sdk = tmp_path / "SDK"

        _write_product_info(ide_home)
        oh_sdk.mkdir()

        # Create SDK version file
        (oh_sdk / "sdk-pkg.json").write_text(
            json.dumps({"data": {"apiVersion": "24"}}), encoding="utf-8"
        )

        # Write other.xml via mock APPDATA
        roaming = tmp_path / "Roaming"
        _write_other_xml(roaming, "DevEcoStudio6.1", str(oh_sdk), None)

        # Create toolchain stubs
        for tool, subdir, exe in [
            ("ohpm", "ohpm/bin", "ohpm.bat"),
            ("hvigor", "hvigor/bin", "hvigorw.bat"),
        ]:
            d = ide_home / "tools" / subdir.split("/")[0] / "bin"
            d.mkdir(parents=True, exist_ok=True)
            (d / exe).write_text("@echo ok")
        node_dir = ide_home / "tools" / "node"
        node_dir.mkdir(parents=True, exist_ok=True)
        (node_dir / "node.exe").write_text("stub")

        with (
            patch.dict(os.environ, {"APPDATA": str(roaming)}),
            patch("src.utils.sdk_discovery.os.name", "nt"),
        ):
            info = discover_from_deveco_home(ide_home)

        assert info.ide_home == ide_home
        assert info.ide_version == "6.1.1"
        assert info.oh_sdk_path == oh_sdk
        assert info.oh_sdk_version == "24"
        assert info.ohpm_path is not None

    def test_raises_on_invalid_path(self):
        with pytest.raises(ValueError, match="does not exist"):
            discover_from_deveco_home("/nonexistent/path")

    def test_raises_on_missing_product_info(self, tmp_path):
        ide_home = tmp_path / "DevEco"
        ide_home.mkdir()
        with pytest.raises(ValueError, match="product-info.json"):
            discover_from_deveco_home(ide_home)

    def test_falls_back_to_bundled_sdk(self, tmp_path):
        ide_home = tmp_path / "DevEco"
        _write_product_info(ide_home)

        bundled = ide_home / "sdk" / "default"
        bundled.mkdir(parents=True)

        with patch.dict(os.environ, {"APPDATA": str(tmp_path / "nonexistent")}):
            info = discover_from_deveco_home(ide_home)

        assert info.oh_sdk_path == bundled


class TestReadIdeInfo:
    def test_reads_info(self, tmp_path):
        _write_product_info(tmp_path)
        version, data_dir = _read_ide_info(tmp_path)
        assert version == "6.1.1"
        assert data_dir == "DevEcoStudio6.1"

    def test_raises_on_missing_data_dir_name(self, tmp_path):
        tmp_path.mkdir(parents=True, exist_ok=True)
        (tmp_path / "product-info.json").write_text(
            json.dumps({"version": "6.1.1"}), encoding="utf-8"
        )
        with pytest.raises(ValueError, match="dataDirectoryName"):
            _read_ide_info(tmp_path)


class TestReadSdkFromOtherXml:
    def test_extracts_sdk_paths(self, tmp_path):
        oh_sdk = tmp_path / "SDK"
        oh_sdk.mkdir()
        _write_other_xml(tmp_path, "DevEcoStudio6.1", str(oh_sdk), "D:/ArkUI-X/Sdk")
        oh, arkuix = _read_sdk_from_other_xml(str(tmp_path), "DevEcoStudio6.1")
        assert oh == oh_sdk
        assert arkuix == Path("D:/ArkUI-X/Sdk")

    def test_returns_none_when_no_xml(self, tmp_path):
        oh, arkuix = _read_sdk_from_other_xml(str(tmp_path), "DevEcoStudio6.1")
        assert oh is None


class TestReadSdkVersion:
    def test_reads_from_sdk_pkg_json(self, tmp_path):
        (tmp_path / "sdk-pkg.json").write_text(
            json.dumps({"data": {"apiVersion": "24"}}), encoding="utf-8"
        )
        assert _read_sdk_version(tmp_path) == "24"

    def test_returns_empty_when_no_file(self, tmp_path):
        assert _read_sdk_version(tmp_path) == ""


class TestFindToolchains:
    def test_finds_toolchain(self, tmp_path):
        # _find_toolchains looks under <IDE_HOME>/tools/{ohpm,hvigor,node}/bin
        bin_dir = tmp_path / "tools" / "ohpm" / "bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "ohpm.bat").write_text("@echo ok")
        tools = _find_toolchains(tmp_path)
        assert tools["ohpm"] == bin_dir / "ohpm.bat"

    def test_returns_none_when_missing(self, tmp_path):
        tools = _find_toolchains(tmp_path)
        assert tools["ohpm"] is None


class TestFindExec:
    def test_finds_bat_on_windows(self, tmp_path):
        (tmp_path / "ohpm.bat").write_text("@echo ok")
        with patch("src.utils.sdk_discovery.os.name", "nt"):
            result = _find_exec(tmp_path, "ohpm")
        assert result == tmp_path / "ohpm.bat"

    def test_finds_plain_exec(self, tmp_path):
        (tmp_path / "node").write_text("#!/bin/sh")
        with patch("src.utils.sdk_discovery.os.name", "posix"):
            result = _find_exec(tmp_path, "node")
        assert result == tmp_path / "node"
