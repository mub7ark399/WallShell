# -*- mode: python ; coding: utf-8 -*-
# PyInstaller recipe for WallShell. Run by build_store.ps1 - you don't need to open this.
# Makes one folder with two programs that share the same files:
#   WallShell.exe      the app window
#   WallShellAuto.exe  Automatic mode (Windows starts it at sign-in)
import os
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

SRC = os.environ["WALLSHELL_SRC"]            # path to wallpaper_calendar.py
KIT = SPECPATH
ICON = os.path.join(KIT, "app.ico")

datas = collect_data_files("customtkinter")
datas += [(ICON, "."), (os.path.join(KIT, "wallshell_release.json"), ".")]
_face = os.path.join(os.path.dirname(SRC), "models", "face_detection_yunet.onnx")
if os.path.exists(_face):                    # face check for auto-straightening pictures
    datas += [(_face, "models")]

hidden = ["hijridate", "jwt", "jwt.algorithms", "cryptography"]
for pkg in ("winrt",):                       # optional: Store startup-task switch
    try:
        hidden += collect_submodules(pkg)
    except Exception:
        pass

a = Analysis(
    [SRC],
    pathex=[os.path.dirname(SRC)],
    datas=datas,
    hiddenimports=hidden,
    excludes=["matplotlib", "pytest", "IPython", "notebook", "scipy", "pandas"],
    noarchive=False,
)
pyz = PYZ(a.pure)

app_exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="WallShell",
              console=False, icon=ICON, upx=False)
auto_exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="WallShellAuto",
               console=False, icon=ICON, upx=False)

coll = COLLECT(app_exe, auto_exe, a.binaries, a.datas, name="WallShell", upx=False)
