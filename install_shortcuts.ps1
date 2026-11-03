# Adds "LinkMap" to the Start Menu and Desktop (current user only)
# and lets .netdiag files open in the app on double-click.
# Run:  powershell -ExecutionPolicy Bypass -File install_shortcuts.ps1
# Remove: delete the two "LinkMap.lnk" files and HKCU:\Software\Classes\.netdiag + LinkMap.Diagram.

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$pyw = Join-Path $env:LOCALAPPDATA "Python\bin\pythonw.exe"
if (-not (Test-Path $pyw)) { $pyw = Join-Path $env:LOCALAPPDATA "Python\pythoncore-3.14-64\pythonw.exe" }
if (-not (Test-Path $pyw)) { throw "pythonw.exe not found - install Python and run setup.bat first." }
$app = Join-Path $here "diagram_app.py"
$ico = Join-Path $here "app.ico"
$progs = [Environment]::GetFolderPath("Programs")
$desk = [Environment]::GetFolderPath("Desktop")

# shortcuts from before the app was renamed
foreach ($old in @((Join-Path $progs "Network Diagram Designer.lnk"), (Join-Path $desk "Network Diagram Designer.lnk"))) {
    if (Test-Path $old) { Remove-Item $old; "Removed old $old" }
}

$shell = New-Object -ComObject WScript.Shell
foreach ($lnk in @((Join-Path $progs "LinkMap.lnk"), (Join-Path $desk "LinkMap.lnk"))) {
    $s = $shell.CreateShortcut($lnk)
    $s.TargetPath = $pyw
    $s.Arguments = '"' + $app + '"'
    $s.WorkingDirectory = $here
    $s.IconLocation = $ico + ",0"
    $s.Description = "LinkMap - draw network diagrams"
    $s.Save()
    "Created $lnk"
}

# .netdiag file association (per user)
$cls = "HKCU:\Software\Classes"
if (Test-Path "$cls\NetworkDiagram.File") { Remove-Item "$cls\NetworkDiagram.File" -Recurse; "Removed old file type NetworkDiagram.File" }
New-Item -Path "$cls\.netdiag" -Force | Out-Null
Set-ItemProperty -Path "$cls\.netdiag" -Name "(default)" -Value "LinkMap.Diagram"
New-Item -Path "$cls\LinkMap.Diagram\DefaultIcon" -Force | Out-Null
Set-ItemProperty -Path "$cls\LinkMap.Diagram" -Name "(default)" -Value "LinkMap Diagram"
Set-ItemProperty -Path "$cls\LinkMap.Diagram\DefaultIcon" -Name "(default)" -Value "$ico,0"
New-Item -Path "$cls\LinkMap.Diagram\shell\open\command" -Force | Out-Null
Set-ItemProperty -Path "$cls\LinkMap.Diagram\shell\open\command" -Name "(default)" -Value ('"' + $pyw + '" "' + $app + '" "%1"')
"Registered .netdiag files"
