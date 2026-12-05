from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
SPEC_PATH = ROOT / "packaging" / "market_data_delta_pipeline.spec"
BUILD_DIR = ROOT / "build"
DIST_DIR = ROOT / "dist"
ONEDIR_NAME = "market-data-delta-pipeline"
TARGET_NAMES = (
    "market_pipeline",
    "sqlite_market_pipeline",
    "security_reference_pipeline",
    "morningstar_etf_pipeline",
)
MACHO_MAGICS = {
    0xFEEDFACF,  # MH_MAGIC_64
    0xCFFAEDFE,  # MH_CIGAM_64
    0xCAFEBABE,  # FAT_MAGIC
    0xBEBAFECA,  # FAT_CIGAM
}


def exe_names() -> tuple[str, ...]:
    suffix = ".exe" if sys.platform == "win32" else ""
    return tuple(f"{name}{suffix}" for name in TARGET_NAMES)


def assert_supported_platform() -> None:
    if sys.platform not in {"win32", "darwin"}:
        raise SystemExit(f"Unsupported platform {sys.platform!r}; expected 'win32' or 'darwin'.")
    if struct.calcsize("P") != 8:
        raise SystemExit(f"64-bit Python is required (pointer_bytes={struct.calcsize('P')}).")


def verify_binary_format(bin_path: Path) -> None:
    if not bin_path.is_file():
        raise FileNotFoundError(f"Executable not found: {bin_path}")
    if sys.platform == "win32":
        with bin_path.open("rb") as fh:
            dos_header = fh.read(64)
            if len(dos_header) < 64 or dos_header[:2] != b"MZ":
                raise ValueError(f"{bin_path} is not a valid MZ executable")
            pe_offset = struct.unpack_from("<I", dos_header, 0x3C)[0]
            fh.seek(pe_offset)
            if fh.read(4) != b"PE\x00\x00":
                raise ValueError(f"{bin_path} is missing PE signature")
            machine = struct.unpack_from("<H", fh.read(20), 0)[0]
            if machine != 0x8664:
                raise ValueError(f"{bin_path} machine=0x{machine:04x}, expected 0x8664 (AMD64)")
            opt_magic = struct.unpack_from("<H", fh.read(2), 0)[0]
            if opt_magic != 0x020B:
                raise ValueError(f"{bin_path} optional magic=0x{opt_magic:04x}, expected 0x020B (PE32+)")
        return

    with bin_path.open("rb") as fh:
        header = fh.read(4)
        if len(header) < 4:
            raise ValueError(f"{bin_path} is truncated")
        magic_be = struct.unpack(">I", header)[0]
        magic_le = struct.unpack("<I", header)[0]
        if magic_be not in MACHO_MAGICS and magic_le not in MACHO_MAGICS:
            raise ValueError(f"{bin_path} is not a valid 64-bit Mach-O binary (magic={header.hex()})")
    if not os.access(bin_path, os.X_OK):
        raise PermissionError(f"{bin_path} is not marked executable")


def _clear_directory_contents(directory: Path) -> None:
    if not directory.is_dir():
        return
    for child in directory.iterdir():
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()


def cmd_build(clean: bool) -> int:
    assert_supported_platform()
    env = os.environ.copy()
    env["BUILD_MODE"] = "onedir"
    staging_dist = BUILD_DIR / "_dist"
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--workpath",
        str(BUILD_DIR),
        "--distpath",
        str(staging_dist),
    ]
    if clean:
        cmd.append("--clean")
    cmd.append(str(SPEC_PATH))

    print("Running:", " ".join(cmd), "(BUILD_MODE=onedir)", flush=True)
    res = subprocess.run(cmd, cwd=str(ROOT), env=env)
    if res.returncode != 0:
        return res.returncode

    out_dir = DIST_DIR / ONEDIR_NAME
    staged_out = staging_dist / ONEDIR_NAME
    out_dir.mkdir(parents=True, exist_ok=True)
    _clear_directory_contents(out_dir)
    for child in staged_out.iterdir():
        shutil.move(str(child), str(out_dir / child.name))

    print("\nBuilt executables:")
    for exe_name in exe_names():
        exe_path = out_dir / exe_name
        size_mb = exe_path.stat().st_size / (1024 * 1024)
        print(f"  {exe_path} ({size_mb:.2f} MB)")
    return 0


def verify_bundle_contents(out_dir: Path) -> None:
    internal_dir = out_dir / "_internal"
    required_paths = [
        internal_dir / "dlt",
        internal_dir / "deltalake",
        internal_dir / "arro3",
        internal_dir / "pyarrow",
        internal_dir / "curl_cffi",
        internal_dir / "certifi",
    ]
    if sys.platform == "win32":
        required_paths.append(internal_dir / "python312.dll")
    missing = [str(p) for p in required_paths if not p.exists()]
    if missing:
        raise FileNotFoundError(
            "Missing expected bundled items in _internal:\n  " + "\n  ".join(missing)
        )
    print(f"  [Bundle OK] {internal_dir} contains expected dependencies")


def cmd_verify(target_dir: Path | None, static_only: bool) -> int:
    assert_supported_platform()
    out_dir = (target_dir or (DIST_DIR / ONEDIR_NAME)).resolve()
    print(f"Verifying executables in {out_dir}...")
    for exe_name in exe_names():
        exe_path = out_dir / exe_name
        verify_binary_format(exe_path)
        size_mb = exe_path.stat().st_size / (1024 * 1024)
        if size_mb <= 0:
            raise ValueError(f"{exe_path} is empty")
        print(f"  [Binary OK] {exe_path} ({size_mb:.2f} MB)")

    verify_bundle_contents(out_dir)

    if static_only:
        return 0

    suffix = ".exe" if sys.platform == "win32" else ""
    try:
        with tempfile.TemporaryDirectory(prefix="mstar_smoke_") as tmp:
            tmp_path = Path(tmp)
            for exe_name in exe_names():
                exe_path = out_dir / exe_name
                proc = subprocess.run(
                    [str(exe_path), "--help"],
                    cwd=str(tmp_path),
                    capture_output=True,
                    text=True,
                    timeout=90,
                )
                if proc.returncode != 0:
                    print(proc.stdout)
                    print(proc.stderr)
                    raise SystemExit(f"{exe_name} --help failed with exit code {proc.returncode}")
                print(f"  [--help OK] {exe_name}", flush=True)

            db_path = tmp_path / "smoke.sqlite3"
            csv_dir = tmp_path / "csv"
            csv_dir.mkdir(parents=True, exist_ok=True)

            conn = sqlite3.connect(db_path)
            conn.execute(
                """
                CREATE TABLE securities (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticker TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    asset_class TEXT NOT NULL,
                    currency_code TEXT NOT NULL,
                    description TEXT,
                    asset_subclass TEXT NOT NULL DEFAULT 'STOCK'
                )
                """
            )
            conn.commit()
            conn.close()

            (csv_dir / "sample.csv").write_text(
                "Fund Name,Ticker,Active/Passive,Morningstar Category,Morningstar Rating,Annualized 5-Year Total Return %\n"
                "Avantis US Large Cap Value ETF,etfs:ARCX:AVLV,Active,Large Value,5,14.25\n",
                encoding="utf-8",
            )

            exe_path = out_dir / f"morningstar_etf_pipeline{suffix}"
            proc = subprocess.run(
                [
                    str(exe_path),
                    "--sqlite-db",
                    str(db_path),
                    "--csv-dir",
                    str(csv_dir),
                ],
                cwd=str(tmp_path),
                capture_output=True,
                text=True,
                timeout=90,
            )
            if proc.returncode != 0:
                print(proc.stdout)
                print(proc.stderr)
                raise SystemExit(
                    f"{exe_path.name} smoke test failed with code {proc.returncode}"
                )

            conn = sqlite3.connect(db_path)
            rows = conn.execute(
                "SELECT ticker, name, asset_class, currency_code, asset_subclass, source FROM securities"
            ).fetchall()
            conn.close()
            if rows != [
                ("AVLV", "Avantis US Large Cap Value ETF", "EQUITY", "USD", "ETF", "morningstar_etf_pipeline")
            ]:
                raise SystemExit(f"Unexpected smoke DB rows: {rows!r}")
            print(f"  [Smoke DB OK] {exe_path.name} upserted 1 row into SQLite", flush=True)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 4551:
            print(
                f"  [BLOCKED BY APPLICATION CONTROL] Static and bundle checks passed, "
                f"but runtime execution was blocked by Windows Application Control (WinError 4551): {exc}"
            )
            return 2
        raise

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Build and verify release executables.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_build = sub.add_parser("build", help="Compile release executables.")
    p_build.add_argument("--clean", action="store_true")

    p_verify = sub.add_parser("verify", help="Verify built or installed executables.")
    p_verify.add_argument("--target-dir", type=Path, default=None)
    p_verify.add_argument("--static-only", action="store_true")

    args = parser.parse_args()
    if args.command == "build":
        return cmd_build(args.clean)
    if args.command == "verify":
        return cmd_verify(args.target_dir, args.static_only)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
