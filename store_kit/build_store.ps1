# ============================================================================
#  WallShell - build the Microsoft Store package (.msix)
#  Start it by double-clicking "Build Store Package.bat".
#  Result: store_kit\output\WallShell_<version>_x64.msix  -> upload it in Partner Center.
# ============================================================================
$ErrorActionPreference = "Continue"      # each step checks its own result
$ProgressPreference = "SilentlyContinue"   # much faster downloads
$Kit   = $PSScriptRoot
$App   = Split-Path $Kit -Parent                      # C:\MyWallpaperApp
$Build = Join-Path $Kit "build"
$Out   = Join-Path $Kit "output"
New-Item -ItemType Directory -Force -Path $Build, $Out | Out-Null

function Step($n, $text) { Write-Host ""; Write-Host "[$n/8] $text" -ForegroundColor Cyan }
function Fail($text) { Write-Host ""; Write-Host "STOPPED: $text" -ForegroundColor Red; exit 1 }

# ---------------------------------------------------------------- 1. settings
Step 1 "Checking your Store details"
$id = Get-Content (Join-Path $Kit "package_identity.json") -Raw | ConvertFrom-Json
if ($id.identity_name -like "PASTE*" -or $id.publisher -notlike "CN=*") {
    Fail "Open store_kit\package_identity.json and paste the 3 values from Partner Center > Product identity."
}
if ($id.version -notmatch '^\d+\.\d+\.\d+\.0$') { Fail "version must look like 1.0.0.0 (last number 0)." }
$rel = Get-Content (Join-Path $Kit "wallshell_release.json") -Raw | ConvertFrom-Json
if (-not $rel.support_email) { Write-Host "  Note: support_email is empty in wallshell_release.json" -ForegroundColor Yellow }
if (-not $rel.privacy_url)   { Write-Host "  Note: privacy_url is empty in wallshell_release.json" -ForegroundColor Yellow }
$Src = Join-Path $App "wallpaper_calendar.py"
if (-not (Test-Path $Src)) { Fail "wallpaper_calendar.py not found in $App" }
Write-Host "  $($id.identity_name)  v$($id.version)"

# ---------------------------------------------------------------- 2. Python
Step 2 "Preparing a clean Python build environment"
$pyExe = "python"; $pyArgs = @()
if (Get-Command py -ErrorAction SilentlyContinue) {
    foreach ($v in "3.13", "3.12") {                   # newest versions every library supports
        & py "-$v" -c "print(1)" *> $null
        if ($LASTEXITCODE -eq 0) { $pyExe = "py"; $pyArgs = @("-$v"); break }
    }
}
Write-Host "  Using: $pyExe $pyArgs"
$Venv = Join-Path $Build "venv"
if (-not (Test-Path (Join-Path $Venv "Scripts\python.exe"))) {
    & $pyExe @pyArgs -m venv $Venv
    if ($LASTEXITCODE -ne 0) { Fail "Couldn't create the build environment." }
}
$VPy = Join-Path $Venv "Scripts\python.exe"

# ---------------------------------------------------------------- 3. libraries
Step 3 "Installing the libraries WallShell needs (first time: a few minutes)"
& $VPy -m pip install --upgrade pip --quiet
& $VPy -m pip install --upgrade --quiet pyinstaller customtkinter pillow hijridate yt-dlp numpy opencv-python "pyjwt[crypto]"
if ($LASTEXITCODE -ne 0) {
    Fail "Some libraries don't support your Python version yet. Run:  winget install Python.Python.3.13  then delete store_kit\build and build again."
}
# optional: lets the app switch its Store startup task on/off
& $VPy -m pip install --upgrade --quiet winrt-runtime winrt-Windows.ApplicationModel winrt-Windows.Foundation *> $null
if ($LASTEXITCODE -ne 0) { Write-Host "  (optional winrt not available - Automatic mode still works)" -ForegroundColor Yellow }

# ---------------------------------------------------------------- 4. FFmpeg
Step 4 "Getting FFmpeg (LGPL build, for videos)"
$FF = Join-Path $Build "ffmpeg"
if (-not (Test-Path (Join-Path $FF "ffmpeg.exe"))) {
    New-Item -ItemType Directory -Force -Path $FF | Out-Null
    $zip = Join-Path $Build "ffmpeg.zip"
    $url = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-lgpl.zip"
    Write-Host "  Downloading from github.com/BtbN/FFmpeg-Builds ..."
    try { Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing -ErrorAction Stop }
    catch { Fail "Couldn't download FFmpeg. Check your internet connection and build again." }
    $tmp = Join-Path $Build "ffmpeg_unzip"
    Expand-Archive -Path $zip -DestinationPath $tmp -Force -ErrorAction Stop
    $bin = Get-ChildItem $tmp -Recurse -Filter ffmpeg.exe | Select-Object -First 1
    Copy-Item (Join-Path $bin.DirectoryName "ffmpeg.exe"), (Join-Path $bin.DirectoryName "ffprobe.exe") $FF
    $lic = Get-ChildItem $tmp -Recurse -Filter LICENSE* | Select-Object -First 1
    if ($lic) { Copy-Item $lic.FullName (Join-Path $FF "FFmpeg_LICENSE.txt") }
    Remove-Item $tmp -Recurse -Force; Remove-Item $zip -Force
}
Write-Host "  OK"

# ---------------------------------------------------------------- 5. WallShell.exe
Step 5 "Building WallShell.exe (2-5 minutes)"
$env:WALLSHELL_SRC = $Src
Push-Location $Build
& $VPy -m PyInstaller --noconfirm --clean --distpath (Join-Path $Build "dist") --workpath (Join-Path $Build "work") (Join-Path $Kit "WallShell.spec")
$code = $LASTEXITCODE
Pop-Location
if ($code -ne 0) { Fail "PyInstaller failed (see the messages above)." }
$Dist = Join-Path $Build "dist\WallShell"

# ---------------------------------------------------------------- 6. package folder
Step 6 "Putting the package together"
$Pkg = Join-Path $Build "package"
if (Test-Path $Pkg) { Remove-Item $Pkg -Recurse -Force }
New-Item -ItemType Directory -Force -Path $Pkg | Out-Null
Copy-Item $Dist (Join-Path $Pkg "WallShell") -Recurse
Copy-Item (Join-Path $Kit "Assets") (Join-Path $Pkg "Assets") -Recurse
$Inner = Join-Path $Pkg "WallShell"
Copy-Item (Join-Path $FF "ffmpeg.exe"), (Join-Path $FF "ffprobe.exe") $Inner
$player = Join-Path $App "WallShellPlayer.exe"
if (Test-Path $player) { Copy-Item $player $Inner } else { Write-Host "  (WallShellPlayer.exe not found - videos use the backup player)" -ForegroundColor Yellow }
$LicDir = Join-Path $Inner "licenses"
Copy-Item (Join-Path $Kit "licenses") $LicDir -Recurse
if (Test-Path (Join-Path $FF "FFmpeg_LICENSE.txt")) { Copy-Item (Join-Path $FF "FFmpeg_LICENSE.txt") $LicDir }
foreach ($f in "TERMS_AND_PRIVACY.txt", "TERMS_AND_PRIVACY_AR.txt") {
    $p = Join-Path $App $f; if (Test-Path $p) { Copy-Item $p $Inner }
}
$xml = Get-Content (Join-Path $Kit "AppxManifest.template.xml") -Raw
$display = if ($id.display_name) { $id.display_name } else { "WallShell" }
$xml = $xml.Replace("__IDENTITY_NAME__", $id.identity_name).Replace("__PUBLISHER__", [Security.SecurityElement]::Escape($id.publisher))
$xml = $xml.Replace("__VERSION__", $id.version).Replace("__PUBLISHER_DISPLAY_NAME__", [Security.SecurityElement]::Escape($id.publisher_display_name))
$xml = $xml.Replace("__DISPLAY_NAME__", $display)
Set-Content -Path (Join-Path $Pkg "AppxManifest.xml") -Value $xml -Encoding UTF8

# ---------------------------------------------------------------- 7. Windows SDK tools
Step 7 "Finding the Windows SDK packaging tools"
function Find-SdkTool($name) {
    $roots = @("${env:ProgramFiles(x86)}\Windows Kits\10\bin", "$env:ProgramFiles\Windows Kits\10\bin")
    foreach ($r in $roots) {
        if (Test-Path $r) {
            $hit = Get-ChildItem $r -Recurse -Filter $name -ErrorAction SilentlyContinue |
                   Where-Object { $_.FullName -match '\\x64\\' } | Sort-Object FullName -Descending | Select-Object -First 1
            if ($hit) { return $hit.FullName }
        }
    }
    return $null
}
$MakeAppx = Find-SdkTool "makeappx.exe"
if (-not $MakeAppx) {
    Write-Host "  Installing the Windows SDK (free, one time, about 10 minutes)..." -ForegroundColor Yellow
    winget install --id Microsoft.WindowsSDK.10.0.26100 --accept-package-agreements --accept-source-agreements
    $MakeAppx = Find-SdkTool "makeappx.exe"
    if (-not $MakeAppx) { Fail "Windows SDK not found. Install 'Windows SDK' from developer.microsoft.com/windows/downloads/windows-sdk then build again." }
}
$MakePri = Join-Path (Split-Path $MakeAppx) "makepri.exe"

# resources.pri lets Windows pick the right icon size for the taskbar, Start and Settings
$cfg = Join-Path $Build "priconfig.xml"
& $MakePri createconfig /cf $cfg /dq en-US /pv 10.0.0 /o | Out-Null
& $MakePri new /pr $Pkg /cf $cfg /mn (Join-Path $Pkg "AppxManifest.xml") /of (Join-Path $Pkg "resources.pri") /o | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Host "  (resources.pri skipped - icons still work)" -ForegroundColor Yellow }

# ---------------------------------------------------------------- 8. .msix
Step 8 "Creating the .msix package"
$Msix = Join-Path $Out ("WallShell_" + $id.version + "_x64.msix")
& $MakeAppx pack /d $Pkg /p $Msix /o
if ($LASTEXITCODE -ne 0) { Fail "makeappx couldn't create the package (see above)." }

Write-Host ""
Write-Host "DONE!  Your Store package:" -ForegroundColor Green
Write-Host "  $Msix" -ForegroundColor Green
Write-Host ""
Write-Host "Next: Partner Center > WallShell > Start your submission > Packages > upload this file."
Write-Host "Optional test before uploading: run 'Test On This PC.bat' (needs Developer Mode)."
explorer.exe $Out
