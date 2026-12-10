# Copyright 2026 Rishin Kumar
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Build the double-clickable app for this computer's operating system.

    .venv/bin/python packaging/build.py          (macOS)
    .venv\\Scripts\\python packaging\\build.py    (Windows)

macOS  -> dist/Finance Command Center.app and dist/Finance-Command-Center-macOS-<arch>.zip
Windows -> dist/Finance Command Center.exe (a single file)

PyInstaller cannot cross-compile: build the Windows app on Windows (or let the
GitHub Actions workflow in .github/workflows/build-apps.yml do both).
Needs: pip install -r requirements.txt -r packaging/requirements-build.txt
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

import nicegui

ROOT = Path(__file__).resolve().parent.parent
NAME = 'Finance Command Center'
BUNDLE_ID = 'app.financecommandcenter.desktop'


def make_icon(target: Path) -> Path:
    """A simple 1024px icon (rising bars on blue); PyInstaller converts it to .icns/.ico."""
    from PIL import Image, ImageDraw
    size = 1024
    image = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((64, 64, size - 64, size - 64), radius=200, fill=(37, 99, 235, 255))
    bars = [(250, 600), (420, 480), (590, 360), (760, 240)]
    for x, top in bars:
        draw.rounded_rectangle((x - 60, top, x + 60, 800), radius=24, fill=(255, 255, 255, 255))
    draw.line([(190, 640), (420, 430), (590, 470), (830, 220)], fill=(134, 239, 172, 255), width=36, joint='curve')
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target)
    return target


def main() -> None:
    system = platform.system()
    if system not in ('Darwin', 'Windows'):
        sys.exit('Builds are made for macOS and Windows. On Linux, run from source (see README).')
    build_dir = ROOT / 'build'
    icon = make_icon(build_dir / 'icon.png')
    command = [
        sys.executable, '-m', 'PyInstaller', str(ROOT / 'main.py'),
        '--name', NAME,
        '--windowed',                        # no terminal window: the app opens straight into its own window
        '--noconfirm', '--clean',
        '--icon', str(icon),
        '--add-data', f'{Path(nicegui.__file__).parent}{os.pathsep}nicegui',
        '--collect-submodules', 'finance_app',   # pages are imported by name at runtime
        '--add-data', f'{ROOT / "LICENSE"}{os.pathsep}.', '--add-data', f'{ROOT / "NOTICE"}{os.pathsep}.',
        '--distpath', str(ROOT / 'dist'), '--workpath', str(build_dir), '--specpath', str(build_dir),
    ]
    if system == 'Darwin':
        # A folder build becomes a normal .app bundle (one-file .app bundles are deprecated).
        command += ['--onedir', '--osx-bundle-identifier', BUNDLE_ID]
    else:
        command += ['--onefile']
    print(' '.join(f'"{c}"' if ' ' in c else c for c in command))
    subprocess.run(command, check=True, cwd=ROOT)
    dist = ROOT / 'dist'
    if system == 'Darwin':
        app = dist / f'{NAME}.app'
        shutil.rmtree(dist / NAME, ignore_errors=True)   # the loose folder; the .app holds everything
        arch = 'apple-silicon' if platform.machine() == 'arm64' else 'intel'
        archive = dist / f'Finance-Command-Center-macOS-{arch}.zip'
        for old in dist.glob('Finance-Command-Center-macOS*.zip'):
            old.unlink()
        # ditto keeps the bundle's symlinks, permissions and signature intact (zip -r does not).
        subprocess.run(['ditto', '-c', '-k', '--keepParent', str(app), str(archive)], check=True)
        print(f'\nBuilt {app}\nShare {archive}')
    else:
        print(f'\nBuilt {dist / (NAME + ".exe")}')


if __name__ == '__main__':
    main()
