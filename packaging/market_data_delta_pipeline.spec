# -*- mode: python ; coding: utf-8 -*-
from __future__ import annotations

import importlib.util
import os
import sysconfig
from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_all,
    collect_data_files,
    collect_dynamic_libs,
    copy_metadata,
)


ROOT = Path(SPECPATH).resolve().parent
ENTRYPOINTS_DIR = ROOT / "packaging" / "entrypoints"
RUNTIME_HOOKS = [str(ROOT / "packaging" / "pyi_rth_utf8.py")]
BUILD_MODE = os.environ.get("BUILD_MODE", "onedir").strip().lower()
if BUILD_MODE not in {"onedir", "onefile"}:
    raise SystemExit(f"Unsupported BUILD_MODE={BUILD_MODE!r}; expected 'onedir' or 'onefile'.")

SITE_PACKAGES = Path(sysconfig.get_paths()["purelib"])
PLATLIB_PACKAGES = Path(sysconfig.get_paths()["platlib"])


def _find_package_dir(package_name: str) -> Path | None:
    for base in (PLATLIB_PACKAGES, SITE_PACKAGES):
        candidate = base / package_name
        if candidate.is_dir():
            return candidate
    return None


def collect_package_static(
    package_name: str,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[str]]:
    """Walk a package directory on disk without importing it (avoids blocked DLL loads)."""
    pkg_dir = _find_package_dir(package_name)
    if pkg_dir is None:
        return [], [], []

    datas: list[tuple[str, str]] = []
    binaries: list[tuple[str, str]] = []
    hiddenimports: list[str] = []

    for path in pkg_dir.rglob("*"):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(pkg_dir)
        dest_dir = str(Path(package_name) / rel.parent)
        suffix = path.suffix.lower()

        if suffix == ".py":
            parts = list(rel.with_suffix("").parts)
            if parts and parts[-1] == "__init__":
                parts = parts[:-1]
            mod_name = ".".join([package_name, *parts]) if parts else package_name
            hiddenimports.append(mod_name)
        elif suffix in {".pyc", ".pyo"}:
            continue
        elif suffix in {".pyd", ".dll", ".so", ".dylib"}:
            binaries.append((str(path), dest_dir))
        else:
            datas.append((str(path), dest_dir))

    return datas, binaries, sorted(set(hiddenimports))


def safe_copy_metadata(names: list[str]) -> list[tuple[str, str]]:
    collected: list[tuple[str, str]] = []
    for name in names:
        try:
            collected.extend(copy_metadata(name))
        except Exception:
            pass
    return collected


def available_modules(names: list[str]) -> list[str]:
    found: list[str] = []
    for name in names:
        try:
            if importlib.util.find_spec(name) is not None:
                found.append(name)
        except Exception:
            pass
    return found


dlt_datas, dlt_binaries, dlt_hidden = collect_package_static("dlt")
deltalake_datas, deltalake_binaries, deltalake_hidden = collect_package_static("deltalake")
arro3_datas, arro3_binaries, arro3_hidden = collect_package_static("arro3")

curl_datas, curl_binaries, curl_hidden = collect_all("curl_cffi")
pyarrow_binaries = collect_dynamic_libs("pyarrow")
pyarrow_datas = collect_data_files("pyarrow")

common_data_pkgs = ["certifi", "tzdata", "pytz"]
common_datas: list[tuple[str, str]] = []
for pkg in common_data_pkgs:
    common_datas.extend(collect_data_files(pkg))

yfinance_datas = collect_data_files("yfinance")
pendulum_datas = collect_data_files("pendulum")

delta_metadata = safe_copy_metadata(
    [
        "dlt",
        "deltalake",
        "arro3-core",
        "pyarrow",
        "yfinance",
        "yahooquery",
        "pandas",
        "pytz",
        "requests",
        "pendulum",
        "sqlglot",
        "fsspec",
        "rich",
    ]
)

ref_metadata = safe_copy_metadata(
    [
        "yfinance",
        "yahooquery",
        "pandas",
        "pytz",
        "requests",
        "lxml",
        "beautifulsoup4",
    ]
)

win32_hidden = available_modules(["win32api", "win32con", "win32file", "pywintypes"])

delta_hidden = sorted(
    set(
        dlt_hidden
        + deltalake_hidden
        + arro3_hidden
        + curl_hidden
        + win32_hidden
        + [
            "sqlite3",
            "dlt.destinations.impl.filesystem",
            "dlt.common.libs.deltalake",
            "dlt.common.libs.pyarrow",
            "dlt.common.libs.pandas",
            "dlt.common.libs.fsspec",
            "dlt.common.normalizers.json.relational",
            "dlt.common.normalizers.naming.snake_case",
            "dlt.common.data_writers.writers",
        ]
    )
)

delta_datas = (
    dlt_datas
    + deltalake_datas
    + arro3_datas
    + curl_datas
    + pyarrow_datas
    + common_datas
    + yfinance_datas
    + pendulum_datas
    + delta_metadata
)
delta_binaries = dlt_binaries + deltalake_binaries + arro3_binaries + curl_binaries + pyarrow_binaries

ref_hidden = sorted(
    set(
        curl_hidden
        + win32_hidden
        + [
            "sqlite3",
            "lxml._elementpath",
            "lxml.etree",
        ]
    )
)
ref_datas = curl_datas + common_datas + yfinance_datas + ref_metadata
ref_binaries = curl_binaries

morningstar_metadata = safe_copy_metadata(
    ["pytz", "pandas", "numpy", "python-dateutil"]
)
morningstar_datas = list(common_datas) + morningstar_metadata
morningstar_hidden = ["sqlite3", "pytz"]

targets = [
    {
        "name": "market_pipeline",
        "script": str(ENTRYPOINTS_DIR / "market_pipeline_main.py"),
        "datas": delta_datas,
        "binaries": delta_binaries,
        "hiddenimports": delta_hidden,
    },
    {
        "name": "sqlite_market_pipeline",
        "script": str(ENTRYPOINTS_DIR / "sqlite_market_pipeline_main.py"),
        "datas": delta_datas,
        "binaries": delta_binaries,
        "hiddenimports": delta_hidden,
    },
    {
        "name": "security_reference_pipeline",
        "script": str(ENTRYPOINTS_DIR / "security_reference_pipeline_main.py"),
        "datas": ref_datas,
        "binaries": ref_binaries,
        "hiddenimports": ref_hidden,
    },
    {
        "name": "morningstar_etf_pipeline",
        "script": str(ENTRYPOINTS_DIR / "morningstar_etf_pipeline_main.py"),
        "datas": morningstar_datas,
        "binaries": [],
        "hiddenimports": morningstar_hidden,
    },
]

analyses = []
exes = []

for target in targets:
    a = Analysis(
        [target["script"]],
        pathex=[str(ROOT)],
        binaries=target["binaries"],
        datas=target["datas"],
        hiddenimports=target["hiddenimports"],
        hookspath=[],
        hooksconfig={},
        runtime_hooks=RUNTIME_HOOKS,
        excludes=[],
        noarchive=False,
        optimize=0,
    )
    pyz = PYZ(a.pure)
    if BUILD_MODE == "onedir":
        exe = EXE(
            pyz,
            a.scripts,
            [],
            exclude_binaries=True,
            name=target["name"],
            debug=False,
            bootloader_ignore_signals=False,
            strip=False,
            upx=False,
            console=True,
        )
    else:
        exe = EXE(
            pyz,
            a.scripts,
            a.binaries,
            a.datas,
            [],
            name=target["name"],
            debug=False,
            bootloader_ignore_signals=False,
            strip=False,
            upx=False,
            runtime_tmpdir=None,
            console=True,
        )
    analyses.append(a)
    exes.append(exe)

if BUILD_MODE == "onedir":
    collect_args: list[object] = []
    for exe, a in zip(exes, analyses):
        collect_args.extend([exe, a.binaries, a.datas])
    coll = COLLECT(
        *collect_args,
        strip=False,
        upx=False,
        name="market-data-delta-pipeline",
    )
