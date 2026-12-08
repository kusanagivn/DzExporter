# Build and release DzExporter

Build each installer on its target OS with Python 3.12 and Tk support. Use the same source commit for every installer. The application version comes from `__version__` in `exporter.py`. Update it and `CHANGELOG.md` together. The current beta uses the Git tag `v0.1-beta` and the Windows MSI product version `0.1.0`. MSI upgrade comparisons use only the numeric version, so changing a prerelease suffix alone keeps the same MSI product version.

The build scripts replace the checkout's `build/` and `dist/` directories on each run. Use a clean checkout or save any artifacts you want to keep before rebuilding.

## macOS disk image

Run these commands from the repository root on macOS. Use a Python build for the architecture you intend to distribute.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-build.txt
./build.sh
hdiutil verify dist/DzExporter.dmg
```

The script uses PyInstaller and `hdiutil` to create `dist/DzExporter.app` and `dist/DzExporter.dmg`. Check the executable architecture with `file dist/DzExporter.app/Contents/MacOS/DzExporter`. Developer ID signing and notarization are separate release steps.

## Standalone Windows x64 executable

Run **Build Windows executable** from the repository's **Actions** tab on the release branch. The workflow builds a single-file `DzExporter.exe` from the selected commit, checks the embedded MIT license, and opens the main window on a Windows runner. Download the `DzExporter-windows-x64` artifact and extract the `.exe` for the release.

## Windows x64 MSI installer

Use 64-bit Python 3.12 and run these commands in Command Prompt from the repository root.

```bat
py -3.12 -m venv .venv
.venv\Scripts\activate.bat
python -m pip install -r requirements-build.txt
build-windows.bat
```

The script creates `dist\DzExporter\DzExporter.exe` and `dist\DzExporter-<version>-x64.msi`. Keep the executable with the rest of its `dist\DzExporter` bundle. Run `build-windows.bat --no-msi` to build only that bundle. The equivalent Git Bash entry point is `./build-windows.sh` with the build environment's Python on `PATH`.

MSI packaging uses WiX v3. `make_msi.py` looks for WiX in `%WIX%`, `.wix\`, then `PATH`, and downloads WiX into `.wix\` if needed. To package an existing bundle using a local WiX installation, run `python make_msi.py --no-download`. Authenticode signing is a separate release step.

## Verify the release candidates

- Install and launch each package on its target OS and architecture. Check the version shown in the DzExporter footer. On Windows, also test that the installer can uninstall cleanly.
- Use copies of a few supported RAW files, including one in a subfolder. Export the previews, open the JPEGs, and confirm the subfolder and metadata behave as documented.
- Save ratings of two and three stars in the output folder. Verify that only the RAW matching a rating of three stars moves to `Selected`. Test an embedded JPEG rating and an XMP sidecar.
- Use **Step 3: Move File List** to move a different RAW by full filename. Check the destination and the app log.
- Verify the source checkout and each installer bundle include the project `LICENSE`. Check `DzExporter.app/Contents/Resources/LICENSE` on macOS and `dist\DzExporter\_internal\LICENSE` before packaging on Windows. Review the licenses and include any required notices for the third-party components in the final binary packages, including the Python runtime, Tcl/Tk, and Pillow and its bundled libraries.

## Publish on GitHub

1. Commit the version, changelog, and source changes. Review the files in the release commit with `git ls-tree -r --name-only HEAD`.
2. Draft a GitHub release for the matching tag and point it to the verified commit. Use the relevant changelog entry as the release notes and mark the current beta as a prerelease.
3. Attach the verified `.dmg` and Windows `.exe` as release assets. Attach the `.msi` if you built and tested it. Include the platform and architecture in each asset name, such as `DzExporter-0.1-beta-macos-arm64.dmg`.
4. Review the target commit, release notes, and assets in the draft, then publish. [GitHub's release documentation](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)

Keep local RAW and JPEG samples under `testraw/`. The Git ignore rules cover local virtual environments, caches, the preview prototype, downloaded tooling, and generated installers. The PNG logo and platform icons are build inputs and belong in the source checkout.
