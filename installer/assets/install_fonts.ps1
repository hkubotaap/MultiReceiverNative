# Installs the fonts that native_ui\bin\multireceiver_native.exe loads from C:\Windows\Fonts.
# Only fonts that are missing on this PC are copied from .\fonts and registered. Needs administrator rights.
# (ASCII only on purpose: the Japanese font names are built from code points.)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$src = Join-Path $here 'fonts'
$dst = Join-Path $env:WINDIR 'Fonts'
$key = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts'

# HG + MIN(U+660E) + CHO(U+671D) + E
$min = [string][char]0x660E + [char]0x671D
$names = [ordered]@{
    'meiryo.ttc'   = 'Meiryo & Meiryo Italic & Meiryo UI & Meiryo UI Italic (TrueType)'
    'meiryob.ttc'  = 'Meiryo Bold & Meiryo Bold Italic & Meiryo UI Bold & Meiryo UI Bold Italic (TrueType)'
    'msgothic.ttc' = 'MS Gothic & MS UI Gothic & MS PGothic (TrueType)'
    'HGRME.TTC'    = "HG${min}E & HGP${min}E & HGS${min}E (TrueType)"
    'consola.ttf'  = 'Consolas (TrueType)'
    'consolab.ttf' = 'Consolas Bold (TrueType)'
    'timesbd.ttf'  = 'Times New Roman Bold (TrueType)'
}

$failed = 0
foreach ($file in $names.Keys) {
    $target = Join-Path $dst $file
    if (Test-Path -LiteralPath $target) { Write-Host "  present  $file"; continue }
    $from = Join-Path $src $file
    if (-not (Test-Path -LiteralPath $from)) { Write-Host "  MISSING  $file (not in $src)"; $failed++; continue }
    try {
        Copy-Item -LiteralPath $from -Destination $target -Force
        New-ItemProperty -Path $key -Name $names[$file] -Value $file -PropertyType String -Force | Out-Null
        Write-Host "  installed $file"
    } catch {
        Write-Host "  FAILED   $file : $($_.Exception.Message)"; $failed++
    }
}
if ($failed -gt 0) { exit 1 }
exit 0
