# Installs the built (unsigned) package folder on THIS PC for testing.
# Needs Developer Mode: Settings > System > For developers > Developer Mode = On.
# Note: with Smart App Control on, the video player may still be blocked until the
# Store signs the app - test pictures, accounts, settings and AI here.
$Pkg = Join-Path $PSScriptRoot "build\package\AppxManifest.xml"
if (-not (Test-Path $Pkg)) { Write-Host "Build first: double-click 'Build Store Package.bat'." -ForegroundColor Red; exit 1 }
Add-AppxPackage -Register $Pkg -ForceApplicationShutdown
if ($?) { Write-Host "Installed. Open WallShell from the Start menu." -ForegroundColor Green
          Write-Host "To remove the test copy later: Settings > Apps > Installed apps > WallShell > Uninstall." }
else    { Write-Host "Couldn't install. Is Developer Mode on? (Settings > System > For developers)" -ForegroundColor Red }
