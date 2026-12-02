# PyInstaller build for a single AutoTyper.exe. Run on Windows:
#   pip install pyinstaller
#   pyinstaller autotyper.spec
# The result is dist\AutoTyper.exe.

from PyInstaller.utils.hooks import collect_data_files

analysis = Analysis(
    ["app.py"],
    datas=collect_data_files("customtkinter"),
    excludes=["pytest", "mypy", "ruff"],
)
archive = PYZ(analysis.pure)
exe = EXE(
    archive,
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    name="AutoTyper",
    console=False,
    upx=False,
)
