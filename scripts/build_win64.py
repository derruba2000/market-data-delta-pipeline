from __future__ import annotations

import argparse
import json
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
REQ_BUILD = ROOT / "packaging" / "requirements-build.txt"
BUILD_DIR = ROOT / "build"
DIST_DIR = ROOT / "dist"
ONEDIR_NAME = "market-data-delta-pipeline"
EXE_NAMES = (
    "market_pipeline.exe",
    "sqlite_market_pipeline.exe",
    "security_reference_pipeline.exe",
    "morningstar_etf_pipeline.exe",
)


def assert_win64_python() -> None:
    if sys.platform != "win32" or struct.calcsize("P") != 8:
        raise SystemExit(
            f"Win64 Python is required (got platform={sys.platform}, pointer_bytes={struct.calcsize('P')})."
        )


def verify_pe_win64(exe_path: Path) -> None:
    if not exe_path.is_file():
        raise FileNotFoundError(f"Executable not found: {exe_path}")
    with exe_path.open("rb") as fh:
        dos_header = fh.read(64)
        if len(dos_header) < 64 or dos_header[:2] != b"MZ":
            raise ValueError(f"{exe_path} is not a valid MZ executable")
        pe_offset = struct.unpack_from("<I", dos_header, 0x3C)[0]
        fh.seek(pe_offset)
        pe_sig = fh.read(4)
        if pe_sig != b"PE\x00\x00":
            raise ValueError(f"{exe_path} is missing PE signature")
        coff_header = fh.read(20)
        machine = struct.unpack_from("<H", coff_header, 0)[0]
        if machine != 0x8664:
            raise ValueError(f"{exe_path} machine=0x{machine:04x}, expected 0x8664 (AMD64)")
        opt_magic = struct.unpack_from("<H", fh.read(2), 0)[0]
        if opt_magic != 0x020B:
            raise ValueError(f"{exe_path} optional magic=0x{opt_magic:04x}, expected 0x020B (PE32+)")


def output_dir_for_mode(mode: str) -> Path:
    return DIST_DIR / ONEDIR_NAME if mode == "onedir" else DIST_DIR


def cmd_install_tools() -> int:
    assert_win64_python()
    cmd = [sys.executable, "-m", "pip", "install", "-r", str(REQ_BUILD)]
    print("Running:", " ".join(cmd))
    return subprocess.run(cmd, cwd=str(ROOT)).returncode


def _clear_directory_contents(directory: Path) -> None:
    if not directory.is_dir():
        return
    for child in directory.iterdir():
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()


def cmd_build(mode: str, clean: bool) -> int:
    assert_win64_python()
    env = os.environ.copy()
    env["BUILD_MODE"] = mode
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

    print("Running:", " ".join(cmd), f"(BUILD_MODE={mode})")
    res = subprocess.run(cmd, cwd=str(ROOT), env=env)
    if res.returncode != 0:
        return res.returncode

    out_dir = output_dir_for_mode(mode)
    if mode == "onedir":
        staged_out = staging_dist / ONEDIR_NAME
        out_dir.mkdir(parents=True, exist_ok=True)
        _clear_directory_contents(out_dir)
        for child in staged_out.iterdir():
            shutil.move(str(child), str(out_dir / child.name))
    else:
        out_dir.mkdir(parents=True, exist_ok=True)
        for exe_name in EXE_NAMES:
            staged_exe = staging_dist / exe_name
            if staged_exe.is_file():
                shutil.move(str(staged_exe), str(out_dir / exe_name))

    print("\nBuilt Win64 executables:")
    for exe_name in EXE_NAMES:
        exe_path = out_dir / exe_name
        size_mb = exe_path.stat().st_size / (1024 * 1024)
        print(f"  {exe_path} ({size_mb:.2f} MB)")
    return 0


def verify_bundle_contents(out_dir: Path) -> None:
    internal_dir = out_dir / "_internal"
    required_paths = [
        internal_dir / "python312.dll",
        internal_dir / "dlt",
        internal_dir / "deltalake",
        internal_dir / "arro3",
        internal_dir / "pyarrow",
        internal_dir / "curl_cffi",
        internal_dir / "certifi",
    ]
    missing = [str(p) for p in required_paths if not p.exists()]
    if missing:
        raise FileNotFoundError(
            "Missing expected bundled items in _internal:\n  " + "\n  ".join(missing)
        )
    print(f"  [Bundle OK] {internal_dir} contains python312.dll, dlt, deltalake, arro3, pyarrow, curl_cffi, certifi")


def cmd_verify(mode: str, static_only: bool = False) -> int:
    out_dir = output_dir_for_mode(mode)
    print(f"Verifying Win64 executables in {out_dir}...")
    for exe_name in EXE_NAMES:
        exe_path = out_dir / exe_name
        verify_pe_win64(exe_path)
        size_mb = exe_path.stat().st_size / (1024 * 1024)
        if size_mb <= 0:
            raise ValueError(f"{exe_path} is empty")
        print(f"  [PE32+ AMD64 OK] {exe_path} ({size_mb:.2f} MB)")

    if mode == "onedir":
        verify_bundle_contents(out_dir)

    if static_only:
        return 0

    try:
        for exe_name in EXE_NAMES:
            exe_path = out_dir / exe_name
            proc = subprocess.run(
                [str(exe_path), "--help"],
                cwd=str(out_dir),
                capture_output=True,
                text=True,
                timeout=60,
            )
            if proc.returncode != 0:
                print(proc.stdout)
                print(proc.stderr)
                raise SystemExit(f"{exe_name} --help failed with exit code {proc.returncode}")
            print(f"  [--help OK] {exe_name}")

        # End-to-end smoke test for morningstar_etf_pipeline.exe using temp SQLite DB & CSV
        with tempfile.TemporaryDirectory(prefix="mstar_smoke_") as tmp:
            tmp_path = Path(tmp)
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

            exe_path = out_dir / "morningstar_etf_pipeline.exe"
            proc = subprocess.run(
                [
                    str(exe_path),
                    "--sqlite-db",
                    str(db_path),
                    "--csv-dir",
                    str(csv_dir),
                ],
                cwd=str(out_dir),
                capture_output=True,
                text=True,
                timeout=60,
            )
            if proc.returncode != 0:
                print(proc.stdout)
                print(proc.stderr)
                raise SystemExit(
                    f"morningstar_etf_pipeline.exe smoke test failed with code {proc.returncode}"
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
            print("  [Smoke DB OK] morningstar_etf_pipeline.exe upserted 1 row into SQLite")
    except OSError as exc:
        if getattr(exc, "winerror", None) == 4551:
            print(
                f"  [BLOCKED BY APPLICATION CONTROL] Static PE32+ and bundle checks passed, "
                f"but runtime execution was blocked by Windows Application Control (WinError 4551): {exc}"
            )
            return 2
        raise

    return 0


def find_signtool() -> Path:
    env_path = os.environ.get("SIGNTOOL_PATH", "").strip()
    if env_path:
        candidate = Path(env_path).expanduser()
        if candidate.is_file():
            return candidate
        raise SystemExit(f"SIGNTOOL_PATH does not exist: {candidate}")

    which_path = shutil.which("signtool")
    if which_path:
        return Path(which_path)

    candidates: list[Path] = []
    for base in (
        Path(r"C:\Program Files (x86)\Windows Kits\10\bin"),
        Path(r"C:\Program Files\Windows Kits\10\bin"),
    ):
        if base.is_dir():
            candidates.extend(base.glob("*/x64/signtool.exe"))

    if candidates:
        candidates.sort(key=lambda p: p.parent.parent.name, reverse=True)
        return candidates[0]

    raise SystemExit(
        "Windows SDK signtool.exe was not found.\n"
        "Install Windows 11 SDK Signing Tools:\n"
        "  winget install --id Microsoft.WindowsSDK.10.0.26100\n"
        "or set SIGNTOOL_PATH to the full path of x64\\signtool.exe."
    )


def find_trusted_signing_dlib() -> Path | None:
    env_dlib = os.environ.get("TRUSTED_SIGNING_DLIB", "").strip()
    if env_dlib:
        candidate = Path(env_dlib).expanduser()
        return candidate if candidate.is_file() else None

    matches: list[Path] = []
    nuget_dir = Path.home() / ".nuget" / "packages" / "microsoft.trusted.signing.client"
    if nuget_dir.is_dir():
        matches.extend(nuget_dir.rglob("Azure.CodeSigning.Dlib.dll"))
    tools_candidate = Path(r"C:\Tools\TrustedSigning\Azure.CodeSigning.Dlib.dll")
    if tools_candidate.is_file():
        matches.append(tools_candidate)

    if not matches:
        return None
    matches.sort(key=lambda p: ("x64" not in str(p).lower(), str(p)))
    return matches[0]


def get_authenticode_statuses(paths: list[Path]) -> list[dict[str, str]]:
    if not paths:
        return []
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False) as tf:
        list_file = Path(tf.name)
        for p in paths:
            tf.write(f"{p}\n")
    try:
        ps_script = (
            f"$paths = Get-Content -LiteralPath '{str(list_file).replace("'", "''")}' -Encoding UTF8; "
            "$res = foreach ($line in $paths) { "
            "  $p = [string]$line; "
            "  $sig = Get-AuthenticodeSignature -LiteralPath $p; "
            "  [PSCustomObject]@{ "
            "    Path = $p; "
            "    Status = [string]$sig.Status; "
            "    Subject = if ($sig.SignerCertificate) { [string]$sig.SignerCertificate.Subject } else { '' } "
            "  } "
            "}; "
            "$res | ConvertTo-Json -Compress"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode != 0:
            raise SystemExit(f"PowerShell signature check failed:\n{proc.stderr}")
        raw = proc.stdout.strip()
        if not raw:
            return []
        parsed = json.loads(raw)
        return [parsed] if isinstance(parsed, dict) else list(parsed)
    finally:
        list_file.unlink(missing_ok=True)


def collect_files_to_sign(out_dir: Path, mode: str, sign_internal: bool) -> list[Path]:
    targets = [out_dir / exe_name for exe_name in EXE_NAMES]
    missing = [str(p) for p in targets if not p.is_file()]
    if missing:
        raise SystemExit("Missing executables to sign (run build first):\n  " + "\n  ".join(missing))

    if mode == "onedir" and sign_internal:
        internal_dir = out_dir / "_internal"
        if internal_dir.is_dir():
            candidates = sorted(
                p
                for p in internal_dir.rglob("*")
                if p.is_file() and p.suffix.lower() in {".pyd", ".dll"}
            )
            statuses = get_authenticode_statuses(candidates)
            unsigned = [
                Path(entry["Path"])
                for entry in statuses
                if entry.get("Status") == "NotSigned"
            ]
            targets.extend(unsigned)
    return targets


def build_signtool_command(signtool: Path, target_file: Path) -> list[str]:
    ts_override = os.environ.get("SIGN_TIMESTAMP_URL", "").strip()

    ts_metadata = os.environ.get("TRUSTED_SIGNING_METADATA", "").strip()
    if ts_metadata:
        metadata_path = Path(ts_metadata).expanduser()
        if not metadata_path.is_file():
            raise SystemExit(f"TRUSTED_SIGNING_METADATA file not found: {metadata_path}")
        dlib = find_trusted_signing_dlib()
        if dlib is None:
            raise SystemExit(
                "TRUSTED_SIGNING_DLIB not found. Install Microsoft.Trusted.Signing.Client "
                "or set TRUSTED_SIGNING_DLIB to Azure.CodeSigning.Dlib.dll."
            )
        ts_url = ts_override or "http://timestamp.acs.microsoft.com"
        return [
            str(signtool),
            "sign",
            "/v",
            "/fd",
            "SHA256",
            "/tr",
            ts_url,
            "/td",
            "SHA256",
            "/dlib",
            str(dlib),
            "/dmdf",
            str(metadata_path),
            str(target_file),
        ]

    pfx_raw = os.environ.get("SIGN_PFX_PATH", "").strip()
    if pfx_raw:
        pfx_path = Path(pfx_raw).expanduser()
        if not pfx_path.is_file():
            raise SystemExit(f"SIGN_PFX_PATH file not found: {pfx_path}")
        ts_url = ts_override or "http://timestamp.digicert.com"
        cmd = [
            str(signtool),
            "sign",
            "/v",
            "/fd",
            "SHA256",
            "/f",
            str(pfx_path),
        ]
        pfx_pw = os.environ.get("SIGN_PFX_PASSWORD", "")
        if pfx_pw:
            cmd.extend(["/p", pfx_pw])
        cmd.extend(["/tr", ts_url, "/td", "SHA256", str(target_file)])
        return cmd

    cert_sha1 = os.environ.get("SIGN_CERT_SHA1", "").strip()
    cert_subject = os.environ.get("SIGN_CERT_SUBJECT", "").strip()
    if cert_sha1 or cert_subject:
        ts_url = ts_override or "http://timestamp.digicert.com"
        cmd = [str(signtool), "sign", "/v", "/fd", "SHA256"]
        if cert_sha1:
            cmd.extend(["/sha1", cert_sha1])
        else:
            cmd.extend(["/n", cert_subject])
        cmd.extend(["/tr", ts_url, "/td", "SHA256", str(target_file)])
        return cmd

    raise SystemExit(
        "No Authenticode signing credentials configured. Set one of:\n"
        "  1) Microsoft Trusted Signing: TRUSTED_SIGNING_METADATA (+ TRUSTED_SIGNING_DLIB)\n"
        "  2) PFX Certificate: SIGN_PFX_PATH (+ optional SIGN_PFX_PASSWORD)\n"
        "  3) Cert Store / USB Token: SIGN_CERT_SHA1 or SIGN_CERT_SUBJECT"
    )


def cmd_sign(mode: str, exe_only: bool = False, dry_run: bool = False) -> int:
    out_dir = output_dir_for_mode(mode)
    targets = collect_files_to_sign(out_dir, mode, sign_internal=not exe_only)
    exes = [p for p in targets if p.suffix.lower() == ".exe"]
    internals = [p for p in targets if p.suffix.lower() != ".exe"]

    if dry_run:
        print(f"[Dry Run] Target directory: {out_dir}")
        print(f"  Executables to sign ({len(exes)}):")
        for p in exes:
            print(f"    {p}")
        print(f"  Unsigned _internal .pyd/.dll files to sign ({len(internals)}):")
        arro3_core = out_dir / "_internal" / "arro3" / "core" / "_core.pyd"
        sample = list(internals[:20])
        if arro3_core in internals and arro3_core not in sample:
            sample.insert(0, arro3_core)
        for p in sample:
            print(f"    {p.relative_to(out_dir)}")
        if len(internals) > len(sample):
            print(f"    ... and {len(internals) - len(sample)} more")

        try:
            signtool = find_signtool()
            print(f"  signtool.exe: {signtool}")
        except SystemExit as exc:
            signtool = Path("signtool.exe")
            print(f"  signtool.exe: NOT FOUND ({exc.code if hasattr(exc, 'code') else exc})")

        try:
            cmd = build_signtool_command(signtool, exes[0])
            redacted = ["***" if i > 0 and cmd[i - 1] == "/p" else part for i, part in enumerate(cmd)]
            print(f"  Signing configuration: READY ({' '.join(redacted)})")
        except SystemExit as exc:
            print(f"  Signing configuration: NOT CONFIGURED ({exc})")
        return 0

    signtool = find_signtool()
    print(f"Signing {len(targets)} file(s) using {signtool}...")
    for target in targets:
        cmd = build_signtool_command(signtool, target)
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            print(proc.stdout)
            print(proc.stderr)
            raise SystemExit(f"signtool failed for {target} (exit {proc.returncode})")
        print(f"  [Signed] {target}")

    print("Verifying executable signatures with signtool verify /pa /v...")
    for exe in exes:
        proc = subprocess.run(
            [str(signtool), "verify", "/pa", "/v", str(exe)],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            print(proc.stdout)
            print(proc.stderr)
            raise SystemExit(f"signtool verify failed for {exe} (exit {proc.returncode})")
        print(f"  [Verified] {exe}")
    return 0


def cmd_verify_signatures(mode: str) -> int:
    out_dir = output_dir_for_mode(mode)
    exe_paths = [out_dir / exe_name for exe_name in EXE_NAMES]
    missing = [str(p) for p in exe_paths if not p.is_file()]
    if missing:
        raise SystemExit("Missing executables:\n  " + "\n  ".join(missing))

    check_paths = list(exe_paths)
    arro3_core = out_dir / "_internal" / "arro3" / "core" / "_core.pyd"
    if arro3_core.is_file():
        check_paths.append(arro3_core)

    statuses = get_authenticode_statuses(check_paths)
    all_exes_valid = True
    exe_set = {str(p) for p in exe_paths}
    for entry in statuses:
        status = entry.get("Status", "Unknown")
        subject = entry.get("Subject") or "none"
        path_str = entry.get("Path", "")
        print(f"  [{status}] {path_str} (Signer: {subject})")
        if path_str in exe_set and status != "Valid":
            all_exes_valid = False

    return 0 if all_exes_valid else 1


def cmd_clean() -> int:
    for path in (BUILD_DIR, DIST_DIR):
        if path.exists():
            shutil.rmtree(path)
            print(f"Removed {path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Build and verify Win64 executables.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("install-tools", help="Install PyInstaller into the current Python env.")

    p_build = sub.add_parser("build", help="Compile Win64 executables.")
    p_build.add_argument("--mode", choices=("onedir", "onefile"), default="onedir")
    p_build.add_argument("--clean", action="store_true")

    p_verify = sub.add_parser("verify", help="Verify built Win64 executables.")
    p_verify.add_argument("--mode", choices=("onedir", "onefile"), default="onedir")
    p_verify.add_argument("--static-only", action="store_true")

    p_sign = sub.add_parser("sign", help="Authenticode-sign built Win64 binaries with signtool.exe.")
    p_sign.add_argument("--mode", choices=("onedir", "onefile"), default="onedir")
    p_sign.add_argument("--exe-only", action="store_true")
    p_sign.add_argument("--dry-run", action="store_true")

    p_vsig = sub.add_parser("verify-signatures", help="Verify Authenticode signatures on built binaries.")
    p_vsig.add_argument("--mode", choices=("onedir", "onefile"), default="onedir")

    sub.add_parser("clean", help="Remove build/ and dist/ directories.")

    args = parser.parse_args()
    if args.command == "install-tools":
        return cmd_install_tools()
    if args.command == "build":
        return cmd_build(args.mode, args.clean)
    if args.command == "verify":
        return cmd_verify(args.mode, static_only=args.static_only)
    if args.command == "sign":
        return cmd_sign(args.mode, exe_only=args.exe_only, dry_run=args.dry_run)
    if args.command == "verify-signatures":
        return cmd_verify_signatures(args.mode)
    if args.command == "clean":
        return cmd_clean()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
