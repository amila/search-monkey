# Builds the installer of the Windows app, on Windows with an Intel or AMD processor. Needs Rust, Node and uv.
#   powershell -File desktop/build-windows.ps1      writes desktop/dist/Search-Monkey-Setup.exe
$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true

Set-Location $PSScriptRoot
$root = (Resolve-Path "..").Path
Remove-Item -Recurse -Force icons, dist, python-download, python-app, target\release\python, target\release\bundle -ErrorAction SilentlyContinue
New-Item -ItemType Directory dist | Out-Null

# A Python of its own, which can be moved, with Search Monkey and all it needs.
$env:UV_PYTHON_INSTALL_DIR = "$PSScriptRoot\python-download"
uv python install --no-bin 3.13
$found = Get-ChildItem python-download -Directory | Where-Object { $_.Name -match '^cpython-3\.13\.\d+-' -and -not $_.LinkType }
Copy-Item -Recurse $found.FullName python-app
$python = "$PSScriptRoot\python-app\python.exe"
uv pip install --python $python --break-system-packages --no-cache "$root[app]"
# Some libraries ship files that are not meant to compile, which does not matter.
$PSNativeCommandUseErrorActionPreference = $false
& $python -m compileall -q -f -j 0 --invalidation-mode unchecked-hash python-app\Lib | Out-Null
$PSNativeCommandUseErrorActionPreference = $true
Remove-Item -Recurse -Force python-download

# The icon, from the picture of the monkey.
& $python -c "import sys; from PIL import Image; Image.open(sys.argv[1]).convert('RGBA').resize((1024, 1024)).save(sys.argv[2])" `
    "$root\src\search_monkey\server\static\monkey.png" dist\monkey.png
npx --yes @tauri-apps/cli@2.13.1 icon dist/monkey.png --output icons | Out-Null

# The installer is signed by nobody: Windows asks before it runs one that was downloaded.
npx --yes @tauri-apps/cli@2.13.1 build --bundles nsis
Copy-Item (Get-ChildItem target\release\bundle\nsis\*-setup.exe).FullName dist\Search-Monkey-Setup.exe
Remove-Item dist\monkey.png
