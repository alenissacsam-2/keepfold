# Keepfold on Windows fleets (MSI and Intune)

Build the MSI (Windows, no admin, no signing, free tools only):

```powershell
powershell -File packaging\windows\build_msi.ps1 -WixDir D:\tools\wix5
```

`-WixDir` holds `wix.dll` from the WiX 5.0.2 nupkg (`tools\net6.0\any`); run `dotnet wix.dll`, so the .NET 6+ runtime is enough, no SDK. Or `dotnet tool install --global wix --version 5.0.2` (needs the SDK) and leave `-WixDir` out. The result is `dist\Keepfold-<version>.msi` with a `.sha256`. It is **not signed**: Windows shows "Unknown publisher" for a manual run; Intune and `msiexec /qn` do not stop on it.

What the MSI does:

- Installs per machine into `C:\Program Files\Keepfold`: `uv.exe`, the Keepfold wheel, `constraints.txt` (the same payload as `KeepfoldSetup.exe`), plus two small scripts.
- A deferred custom action (SYSTEM) runs `install.cmd`: `uv venv --python 3.14`, then `uv pip install` of the wheel with the locked constraints, into `Program Files\Keepfold\venv`. **This needs internet once** (Python and the dependencies download). Allow `github.com` / `pypi.org` / `files.pythonhosted.org` through the proxy for the install.
- Adds `Program Files\Keepfold\venv\Scripts` to the machine PATH (the `keepfold` command).
- Uninstall runs `uninstall.cmd` (deletes `venv`, `python`, `cache`), then removes the files and the PATH entry. The users' vaults and `~/.keepfold` stay.
- `UpgradeCode` is fixed (`6A6D81AA-0C25-49B0-A8C3-6A8F46EAC778`): a newer MSI replaces the older one. Never change it. `ProductCode` is new per build.

The MSI does not set up AI apps (Claude etc.) or shortcuts: that stays per user (`keepfold setup`, or the user runs the app). Differences from `KeepfoldSetup.exe`: per machine, no per-user shortcuts or registry entries.

## Silent commands

```
Install:    msiexec /i Keepfold-0.9.0.msi /qn /norestart /l*v %TEMP%\keepfold-msi.log
Uninstall:  msiexec /x Keepfold-0.9.0.msi /qn /norestart
```

Exit 0 = success, 3010 = success, restart wanted (not expected).

## Intune (Win32 app)

Wrap with Microsoft's Win32 Content Prep Tool (`IntuneWinAppUtil.exe`, from github.com/microsoft/Microsoft-Win32-Content-Prep-Tool). It is **not downloaded or bundled here**: download it yourself from Microsoft's repository. Then:

```
IntuneWinAppUtil.exe -c C:\src\keepfold-msi -s Keepfold-0.9.0.msi -o C:\out -q
```

`-c` is a folder holding only the MSI, `-s` the setup file, `-o` the output folder. The output is `Keepfold-0.9.0.intunewin`. In the Intune admin centre: Apps, Windows, Add, **Windows app (Win32)**, upload that file. Settings:

| Field | Value |
| --- | --- |
| Install command | `msiexec /i "Keepfold-0.9.0.msi" /qn /norestart` |
| Uninstall command | `msiexec /x "{ProductCode}" /qn /norestart` (read the ProductCode from the MSI's Property table; it changes each build) |
| Install behaviour | System |
| Restart behaviour | No specific action |
| Return codes | defaults (0 success, 1707 success, 3010 soft reboot, 1641 hard reboot, 1618 retry) |
| Requirements | 64-bit, Windows 10 1809 or newer |

Detection rule, choose one:

- **MSI rule** (simplest): type MSI, product code = the build's ProductCode; "Product version check" = equals or greater than the version. Upgrades then work because a newer product code and version replace the old.
- **File rule**: path `C:\Program Files\Keepfold\venv\Scripts`, file `keepfold.exe`, detection method "File or folder exists". It proves the custom action finished (the venv exists), which the MSI rule alone does not.

Prefer the file rule, since the venv step is where a blocked proxy fails. Supersedence: give the new app version "Supersede" on the old app, or just update the same app's file and detection version.

Status: the MSI builds and its tables were read back (`wix msi decompile`: UpgradeCode, MajorUpgrade, the two custom actions, the PATH entry). An install on a test machine, the Intune upload and the proxy behaviour are **untested**: the maintainer's PC has no admin test box. `.github/workflows/fleet.yml` (job `msi`) installs and removes it on a clean runner; until that run is green the install stays unproven.
