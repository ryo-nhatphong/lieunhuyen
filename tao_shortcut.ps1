$WshShell = New-Object -ComObject WScript.Shell
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $ScriptDir) {
    $ScriptDir = 'E:\Ryo_work\ver2\CineWeaveStudio_v1'
}

$Pythonw = Join-Path $ScriptDir "runtime\python\pythonw.exe"
if (-not (Test-Path $Pythonw)) {
    $Pythonw = Join-Path $ScriptDir "..\CineWeaveStudio_v1\runtime\python\pythonw.exe"
}
$ControlPanel = Join-Path $ScriptDir "control_panel.py"
$Icon = Join-Path $ScriptDir "cineweave.ico"

$DesktopLocations = @(
    [System.Environment]::GetFolderPath('Desktop'),
    "C:\Users\Public\Desktop",
    "C:\Users\lehoa\OneDrive\Máy tính",
    "C:\Users\lehoa\Desktop"
) | Select-Object -Unique

$Created = 0
foreach ($Desktop in $DesktopLocations) {
    if (-not [string]::IsNullOrWhiteSpace($Desktop) -and (Test-Path $Desktop)) {
        try {
            $ShortcutPath = Join-Path $Desktop "CineWeave Studio.lnk"
            $Shortcut = $WshShell.CreateShortcut($ShortcutPath)
            if (Test-Path $Pythonw) {
                $Shortcut.TargetPath = $Pythonw
                $Shortcut.Arguments = "`"$ControlPanel`""
            } else {
                $Shortcut.TargetPath = Join-Path $ScriptDir "CineWeave_Panel.bat"
            }
            $Shortcut.WorkingDirectory = $ScriptDir
            $Shortcut.Description = "Bảng Điều Khiển CineWeave Studio"
            if (Test-Path $Icon) {
                $Shortcut.IconLocation = $Icon
            }
            $Shortcut.Save()
            Write-Host "[OK] Da tao shortcut tai: $ShortcutPath" -ForegroundColor Green
            $Created++
        } catch {
            Write-Host "[!] Khong the ghi vao $Desktop : $_" -ForegroundColor Yellow
        }
    }
}

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "  CineWeave Studio - Tao $Created Shortcut Thanh Cong!" -ForegroundColor Green
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "Loi tat se mo truc tiep Bang Dieu Khien CineWeave Studio ma khong can bat cmd den." -ForegroundColor White
Write-Host ""
