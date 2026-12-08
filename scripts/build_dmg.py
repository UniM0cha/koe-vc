#!/usr/bin/env python3
"""Generate macOS .icns icon and build standalone KoeVC.app + .dmg installer."""

import argparse
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

BASE = Path(__file__).resolve().parent.parent
BUILD_PY = BASE / ".build_venv/bin/python"
PYINSTALLER = BASE / ".build_venv/bin/pyinstaller"
VST3_SRC = Path.home() / "Library/Audio/Plug-Ins/VST3/beatrice_2.0.0-rc.3.vst3"
ENTITLEMENTS = BASE / "scripts/entitlements.plist"
DIST_DIR = BASE / "dist"
WORK_DIR = BASE / "build_tmp"
APP_NAME = "KoeVC"
DMG_NAME = "KoeVC-1.0.0-arm64.dmg"


def create_icns(out_icns: Path) -> None:
    """Create a crisp macOS dark squircle app icon with glowing audio waveform bars."""
    size = 1024
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Background rounded square with subtle vertical gradient
    pad = 84
    bg = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    bg_draw = ImageDraw.Draw(bg)
    for y in range(pad, size - pad):
        t = (y - pad) / (size - 2 * pad)
        r = int(24 + t * 14)
        g = int(30 + t * 20)
        b = int(52 + t * 34)
        bg_draw.line([(pad, y), (size - pad, y)], fill=(r, g, b, 255))

    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([pad, pad, size - pad, size - pad], radius=190, fill=255)
    img.paste(bg, (0, 0), mask)

    # Subtle inner border ring
    draw.rounded_rectangle(
        [pad + 4, pad + 4, size - pad - 4, size - pad - 4],
        radius=186,
        outline=(96, 165, 250, 90),
        width=6,
    )

    # Glowing audio waveform bars centered in squircle
    bars = [
        (244, 150, (59, 130, 246, 255)),
        (333, 300, (56, 189, 248, 255)),
        (422, 440, (52, 211, 153, 255)),
        (512, 540, (96, 165, 250, 255)),
        (602, 440, (52, 211, 153, 255)),
        (691, 300, (56, 189, 248, 255)),
        (780, 150, (59, 130, 246, 255)),
    ]
    cy = 512
    bw = 50
    for cx, h, col in bars:
        draw.rounded_rectangle(
            [cx - bw // 2, cy - h // 2, cx + bw // 2, cy + h // 2],
            radius=25,
            fill=col,
        )

    iconset = WORK_DIR / "KoeVC.iconset"
    if iconset.exists():
        shutil.rmtree(iconset)
    iconset.mkdir(parents=True, exist_ok=True)
    for s in [16, 32, 64, 128, 256, 512]:
        img.resize((s, s), Image.Resampling.LANCZOS).save(iconset / f"icon_{s}x{s}.png")
        img.resize((s * 2, s * 2), Image.Resampling.LANCZOS).save(iconset / f"icon_{s}x{s}@2x.png")

    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out_icns)], check=True)
    print(f"Created icon -> {out_icns}", flush=True)


def build_app(icns_path: Path) -> Path:
    if DIST_DIR.exists():
        shutil.rmtree(DIST_DIR)
    cmd = [
        str(PYINSTALLER),
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--name", APP_NAME,
        "--icon", str(icns_path),
        "--distpath", str(DIST_DIR),
        "--workpath", str(WORK_DIR / "pyi_work"),
        "--specpath", str(WORK_DIR),
        "--add-data", f"{BASE / 'check.svg'}:.",
        "--add-data", f"{BASE / 'chevron_down.svg'}:.",
    ]
    local_models = BASE / "models"
    if local_models.exists() and any(local_models.rglob("*.toml")):
        cmd.extend(["--add-data", f"{local_models}:models"])
    cmd.extend([
        "--exclude-module", "PySide6.QtWebEngineCore",
        "--exclude-module", "PySide6.QtWebEngineWidgets",
        "--exclude-module", "PySide6.QtQml",
        "--exclude-module", "PySide6.QtQuick",
        "--exclude-module", "PySide6.Qt3DCore",
        "--exclude-module", "PySide6.QtPdf",
        "--exclude-module", "PySide6.QtSql",
        "--exclude-module", "PySide6.QtMultimedia",
        str(BASE / "koe_vc_ui.py"),
    ])
    print("Running PyInstaller...", flush=True)
    subprocess.run(cmd, check=True)
    app_path = DIST_DIR / f"{APP_NAME}.app"
    if not app_path.exists():
        raise RuntimeError(f"Missing built app at {app_path}")
    return app_path


def _is_macho(path: Path) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    try:
        with open(path, "rb") as f:
            magic = f.read(4)
        return magic in {
            b"\xfe\xed\xfa\xce",
            b"\xce\xfa\xed\xfe",
            b"\xfe\xed\xfa\xcf",
            b"\xcf\xfa\xed\xfe",
            b"\xca\xfe\xba\xbe",
            b"\xbe\xba\xfe\xca",
        }
    except OSError:
        return False


def _codesign(target: Path, identity: str, with_entitlements: bool = False) -> None:
    cmd = ["codesign", "--force"]
    if identity != "-":
        cmd.extend(["--options", "runtime", "--timestamp"])
        if with_entitlements and ENTITLEMENTS.exists():
            cmd.extend(["--entitlements", str(ENTITLEMENTS)])
    cmd.extend(["--sign", identity, str(target)])
    subprocess.run(cmd, check=True)


def _sign_app_inside_out(app_path: Path, identity: str) -> None:
    """Sign all nested Mach-O binaries, frameworks, and bundles inside-out for Apple notarization."""
    # 1. Sign all nested Mach-O files (excluding the main app executable, signed last with the bundle)
    main_exec = (app_path / "Contents/MacOS" / APP_NAME).resolve()
    machos = []
    for p in app_path.rglob("*"):
        if _is_macho(p) and p.resolve() != main_exec:
            machos.append(p)
    # Deepest paths first
    machos.sort(key=lambda x: len(x.parts), reverse=True)
    for m in machos:
        _codesign(m, identity, with_entitlements=False)

    # 2. Sign nested bundles (.framework, .driver, .vst3, .app) deepest first
    bundles = [
        p for p in app_path.rglob("*")
        if p.is_dir() and not p.is_symlink() and p.suffix in {".framework", ".driver", ".vst3", ".app"}
    ]
    bundles.sort(key=lambda x: len(x.parts), reverse=True)
    for b in bundles:
        _codesign(b, identity, with_entitlements=(b.suffix in {".vst3", ".driver"}))

    # 3. Sign main app bundle with entitlements
    _codesign(app_path, identity, with_entitlements=True)


def patch_plist_and_sign(app_path: Path, identity: str = "-") -> None:
    plist_path = app_path / "Contents/Info.plist"
    with open(plist_path, "rb") as f:
        pl = plistlib.load(f)
    pl["CFBundleDisplayName"] = "Koe VC"
    pl["CFBundleName"] = "KoeVC"
    pl["CFBundleIdentifier"] = "com.koevc.app"
    pl["CFBundleShortVersionString"] = "1.0.0"
    pl["CFBundleVersion"] = "1.0.0"
    pl["NSHighResolutionCapable"] = True
    pl["NSMicrophoneUsageDescription"] = "실시간 음성 변환을 위해 마이크 입력 권한이 필요합니다."
    pl["LSMinimumSystemVersion"] = "13.0"
    with open(plist_path, "wb") as f:
        plistlib.dump(pl, f)
    print("Updated Info.plist with NSMicrophoneUsageDescription", flush=True)

    # Copy nested macOS bundles (.driver, .vst3) cleanly into Contents/Resources/bundled
    # (bypassing PyInstaller's __dot__ mangling and Frameworks symlink duplication)
    bundled_dir = app_path / "Contents/Resources/bundled"
    if bundled_dir.exists():
        shutil.rmtree(bundled_dir)
    bundled_dir.mkdir(parents=True, exist_ok=True)
    drivers_dir = BASE / "drivers"
    if drivers_dir.exists():
        for drv in sorted(drivers_dir.glob("*.driver")):
            subprocess.run(["cp", "-R", str(drv), str(bundled_dir / drv.name)], check=True)
    if VST3_SRC.exists():
        subprocess.run(["cp", "-R", str(VST3_SRC), str(bundled_dir / VST3_SRC.name)], check=True)
    print("Copied nested .driver and .vst3 bundles into Contents/Resources/bundled", flush=True)

    # Clean quarantine xattrs & sign inside-out
    subprocess.run(["xattr", "-cr", str(app_path)], check=False)
    _sign_app_inside_out(app_path, identity)
    print(f"Codesigned .app cleanly inside-out (identity={identity})", flush=True)


def create_dmg(app_path: Path, identity: str = "-", notary_profile: str = "") -> Path:
    staging = WORK_DIR / "dmg_staging"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True, exist_ok=True)

    # Copy .app into staging and add /Applications drag-install symlink
    subprocess.run(["cp", "-R", str(app_path), str(staging / app_path.name)], check=True)
    (staging / "Applications").symlink_to("/Applications")

    dmg_out = BASE / DMG_NAME
    if dmg_out.exists():
        dmg_out.unlink()

    subprocess.run(
        [
            "hdiutil", "create",
            "-volname", "Koe VC",
            "-srcfolder", str(staging),
            "-ov",
            "-format", "UDZO",
            str(dmg_out),
        ],
        check=True,
    )
    if identity != "-":
        subprocess.run(["codesign", "--force", "--timestamp", "--sign", identity, str(dmg_out)], check=True)
    if notary_profile:
        print(f"Submitting {dmg_out.name} for Apple notarization (profile={notary_profile})...", flush=True)
        subprocess.run(
            ["xcrun", "notarytool", "submit", str(dmg_out), "--keychain-profile", notary_profile, "--wait"],
            check=True,
        )
        subprocess.run(["xcrun", "stapler", "staple", str(dmg_out)], check=True)
        print("Notarized and stapled DMG cleanly!", flush=True)
    mb = dmg_out.stat().st_size / (1024 * 1024)
    print(f"DMG CREATED: {dmg_out} ({mb:.1f} MB)", flush=True)
    return dmg_out


def main() -> None:
    parser = argparse.ArgumentParser(description="Build KoeVC.app and .dmg")
    parser.add_argument(
        "--sign-identity",
        default="-",
        help='Codesign identity (default: "-" ad-hoc, or "Developer ID Application: Name (TEAMID)")',
    )
    parser.add_argument(
        "--notary-profile",
        default="",
        help="Optional xcrun notarytool keychain profile name for Apple notarization",
    )
    args = parser.parse_args()

    WORK_DIR.mkdir(parents=True, exist_ok=True)
    icns = WORK_DIR / "KoeVC.icns"
    create_icns(icns)
    app_path = build_app(icns)
    patch_plist_and_sign(app_path, identity=args.sign_identity)
    dmg_path = create_dmg(app_path, identity=args.sign_identity, notary_profile=args.notary_profile)
    print(f"\nALL DONE!\n  APP: {app_path}\n  DMG: {dmg_path}", flush=True)


if __name__ == "__main__":
    main()
