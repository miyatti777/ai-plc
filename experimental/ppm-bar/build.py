#!/usr/bin/env python3
"""PPMBar（PPM.app）を手元の Mac でビルドする。Command Line Tools の swiftc を使い、ダウンロードはしない。

    python3 tools/PPMBar/build.py --repo <プロジェクト> [--out ~/Applications] [--scope full]

読むリポジトリの場所と Python の場所は、アプリの Info.plist に書く。既定の場所は持たないので --repo は必須。
終了コード: 0＝できた／2＝引数か環境が足りない／ほか＝コンパイルか署名の失敗
"""
from __future__ import annotations

import argparse
import platform
import plistlib
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCES = ("Core.swift", "Panel.swift", "App.swift")
SCRIPTS = (".claude/skills/ppm/ppm_state.py", ".cursor/skills/ppm/ppm_state.py")
MIN_MACOS = "13.0"


def stop(message: str):
    print(f"[HOLD] {message}", file=sys.stderr)
    raise SystemExit(2)


def python_path(given: str | None) -> str:
    """PyYAML を読み込める Python の絶対パス。画面のアプリは PATH を引き継がないので、実体の場所を埋め込む"""
    try:
        found = subprocess.run([given or sys.executable, "-c", "import sys, yaml; print(sys.executable)"],
                               capture_output=True, text=True)
    except OSError as exc:
        stop(f"Python を起動できない: {exc}")
    path = found.stdout.strip()
    if found.returncode or not Path(path).is_absolute():
        stop(f"この Python（{given or sys.executable}）では PyYAML を読み込めない。--python で PyYAML の入った Python を指定する")
    return path


def info(repo: Path, python: str, scope: str) -> dict:
    version = (HERE / "VERSION").read_text(encoding="utf-8").strip()
    return {
        "CFBundleName": "PPM", "CFBundleDisplayName": "PPM", "CFBundleIdentifier": "local.aiplc.ppm-bar",
        "CFBundleExecutable": "PPMBar", "CFBundlePackageType": "APPL", "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleShortVersionString": version.split("-")[0], "CFBundleVersion": "1",
        "CFBundleSupportedPlatforms": ["MacOSX"], "LSMinimumSystemVersion": MIN_MACOS,
        "LSUIElement": True, "NSHighResolutionCapable": True,
        "PPMBarVersion": version, "PPMRoot": str(repo), "PPMPython": python, "PPMScope": scope,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PPM.app をビルドする")
    ap.add_argument("--repo", required=True, type=Path, help="読むプロジェクト（AI-PLC を入れたリポジトリ）のフォルダ")
    ap.add_argument("--out", type=Path, default=HERE / "build", help="PPM.app を作るフォルダ（既定はこのフォルダの build/）")
    ap.add_argument("--python", default=None, help="PyYAML の入った Python（既定は、いま build.py を動かしている Python）")
    ap.add_argument("--scope", choices=("full", "work"), default="work",
                    help="work＝設定（state_reader）で許した案件の題名だけを出し、残りは件数にする（既定）／full＝題名を全部出す")
    ap.add_argument("--vfsoverlay", type=Path, default=None, help="Command Line Tools の定義の重なりを避ける overlay（README.md）")
    args = ap.parse_args(argv)

    repo = args.repo.expanduser().resolve()
    if not any((repo / s).is_file() for s in SCRIPTS):
        stop(f"{repo} に ppm_state.py が無い（{' か '.join(SCRIPTS)}）。AI-PLC v2.8.0 以降を入れたプロジェクトを指定する")
    python = python_path(args.python)
    if sys.platform != "darwin":
        stop("ビルドは macOS でだけできる")

    app = args.out.expanduser().resolve() / "PPM.app"
    macos = app / "Contents" / "MacOS"
    macos.mkdir(parents=True, exist_ok=True)
    overlay = str(args.vfsoverlay.expanduser().resolve()) if args.vfsoverlay else None
    extra = ["-Xcc", "-ivfsoverlay", "-Xcc", overlay, "-vfsoverlay", overlay] if overlay else []
    try:
        subprocess.run(["xcrun", "swiftc", *extra, "-O", "-target", f"{platform.machine()}-apple-macosx{MIN_MACOS}",
                        "-framework", "AppKit", "-framework", "SwiftUI", *(str(HERE / s) for s in SOURCES),
                        "-o", str(macos / "PPMBar")], check=True)
        with (app / "Contents" / "Info.plist").open("wb") as f:
            plistlib.dump(info(repo, python, args.scope), f)
        subprocess.run(["codesign", "--force", "--sign", "-", str(app)], check=True)
    except FileNotFoundError as exc:
        stop(f"{exc.filename} が無い。Command Line Tools を入れる（xcode-select --install）")
    except subprocess.CalledProcessError as exc:
        print(f"[ERROR] ビルドに失敗した: {exc.cmd[0]}（終了コード {exc.returncode}）", file=sys.stderr)
        return 1
    print(app)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
