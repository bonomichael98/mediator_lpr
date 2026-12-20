# setup_this_pc.ps1
# -----------------
# Sets up ONE PC to run the license plate program from the shared drive.
# Run it once on each PC by double-clicking "Set up this PC.bat".
#
# What it does:
#   1. Checks Python 3.12 is installed (and says how to install it if not).
#   2. Makes the program's own Python environment on this PC, in
#      %USERPROFILE%\.venvs\license-plate, and installs the libraries from
#      requirements.txt into it. (Kept on each PC, not the shared drive,
#      because it's large and Python runs faster from a local disk.)
#   3. Asks which programs this PC should have on its desktop: User, Admin
#      and Viewer (the Viewer only starts live cameras).
#
# Safe to run again: it only adds what's missing and updates the libraries.

param(
    [string]$VenvPath = "$env:USERPROFILE\.venvs\license-plate",
    [switch]$NoShortcuts
)
$ErrorActionPreference = "Stop"
$project = $PSScriptRoot           # the folder this script is in (the shared copy)

Write-Host "Setting up this PC for the license plate program in:" -ForegroundColor Cyan
Write-Host "  $project`n"

# 1. Python 3.12 ("py" is the Python launcher that comes with Python).
$python = $null
try { $python = (& py -3.12 -c "import sys; print(sys.executable)" 2>$null) } catch {}
if (-not $python) {
    Write-Host "Python 3.12 isn't installed on this PC." -ForegroundColor Yellow
    Write-Host "Install it, then run this setup again. The easiest way is to run:"
    Write-Host "  winget install Python.Python.3.12"
    Write-Host "or download it from https://www.python.org/downloads/"
    exit 1
}
Write-Host "Found Python 3.12: $python"

# 2. The program's own Python environment, with its libraries.
if (-not (Test-Path "$VenvPath\Scripts\python.exe")) {
    Write-Host "Creating the program's Python environment in $VenvPath ..."
    & py -3.12 -m venv $VenvPath
}
$venvPython = "$VenvPath\Scripts\python.exe"
Write-Host "Installing the libraries (the first time can take several minutes)..."
& $venvPython -m pip install --upgrade pip --quiet
& $venvPython -m pip install -r "$project\requirements.txt" --quiet
if ($LASTEXITCODE -ne 0) { Write-Host "Installing the libraries failed. See the messages above." -ForegroundColor Red; exit 1 }
Write-Host "Libraries installed."

# 3. Desktop shortcuts.
if (-not $NoShortcuts) {
    $desktop = [Environment]::GetFolderPath("Desktop")
    $shell = New-Object -ComObject WScript.Shell
    function New-ProgramShortcut($name, $script, $icon) {
        $link = $shell.CreateShortcut("$desktop\$name.lnk")
        $link.TargetPath = "$VenvPath\Scripts\pythonw.exe"   # pythonw = no black console window
        $link.Arguments = "`"$project\$script`""
        $link.WorkingDirectory = $project
        $link.IconLocation = "$env:WINDIR\System32\shell32.dll,$icon"
        $link.Save()
        Write-Host "Shortcut made: $name"
    }
    foreach ($program in @(@("User", "user_ui.py", 22, "search, flagged plates, alerts"),
                           @("Admin", "admin_ui.py", 21, "everything, needs the admin password"),
                           @("Viewer", "viewer_ui.py", 18, "only starts live cameras, no alerts"))) {
        $answer = Read-Host "Put the $($program[0]) program ($($program[3])) on this PC's desktop? (y/n)"
        if ($answer -match '^[yY]') { New-ProgramShortcut "License Plate $($program[0])" $program[1] $program[2] }
    }
}

Write-Host "`nDone. This PC is ready." -ForegroundColor Green
Write-Host "The first time the program reads plates it downloads its plate-reading"
Write-Host "models, so that needs an internet connection once."
