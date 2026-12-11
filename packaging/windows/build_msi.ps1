# Build dist\Keepfold-<version>.msi (Windows). Free tools only: WiX v5 (MS-RL) run from its nupkg
# with the .NET runtime, so no SDK, no admin, nothing added to the repo.
#   powershell -File packaging\windows\build_msi.ps1 [-WixDir D:\tools\wix5]
# -WixDir holds wix.dll (the nupkg's tools\net6.0\any). Default: $env:KEEPFOLD_WIX_DIR, else the
# `wix` command on PATH (`dotnet tool install --global wix --version 5.0.2`).
param([string]$WixDir = $env:KEEPFOLD_WIX_DIR)
$ErrorActionPreference = 'Stop'
$root = Resolve-Path "$PSScriptRoot\..\.."
$stage = "$root\dist\msi-build"
$payload = "$stage\payload"
Remove-Item -Recurse -Force $stage -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $payload | Out-Null
$uv = (Get-Command uv).Source
# the same payload installer/build.py stages: wheel, locked constraints, x64 uv.exe
& $uv build --wheel --out-dir $payload; if ($LASTEXITCODE) { throw 'uv build failed' }
& $uv export --frozen --no-dev --all-extras --no-emit-project --no-hashes --quiet -o "$payload\constraints.txt"
if ($LASTEXITCODE) { throw 'uv export failed' }
Copy-Item $uv "$payload\uv.exe"
# MSI ProductVersion is numeric a.b.c: drop any pre-release suffix
$ver = (& $uv version --short).Trim() -replace '^(\d+\.\d+\.\d+).*', '$1'
$out = "$root\dist\Keepfold-$ver.msi"
$wix = if ($WixDir) { @('dotnet', "$WixDir\wix.dll") } else { @('wix') }
$args2 = @('build', '-arch', 'x64', '-d', "Version=$ver", '-d', "PayloadDir=$payload",
           '-b', $PSScriptRoot, '-o', $out, "$PSScriptRoot\keepfold.wxs")
& $wix[0] @($wix[1..($wix.Length - 1)] | Where-Object { $_ }) @args2
if ($LASTEXITCODE) { throw 'wix build failed' }
(Get-FileHash $out -Algorithm SHA256).Hash.ToLower() + "  Keepfold-$ver.msi" |
    Set-Content -Encoding ascii "$out.sha256"
Write-Host "built $out"
