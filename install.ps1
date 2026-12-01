param([switch]$Force)

$ErrorActionPreference = 'Stop'
$project = $PSScriptRoot
$python = Join-Path $project '.venv\Scripts\pythonw.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Environnement Python introuvable : $python. Suivez les instructions du README."
}
foreach ($tool in @('ffmpeg', 'ffprobe')) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        throw "$tool est introuvable dans le PATH."
    }
}
$dataDir = Join-Path $env:LOCALAPPDATA 'VLC-Clipstral'
$extensionsDir = Join-Path $env:APPDATA 'vlc\lua\extensions'
$installedExtension = Join-Path $extensionsDir 'clipstral.lua'
$projectFile = Join-Path $dataDir 'project-path.txt'
if (-not $Force) {
    if ((Test-Path -LiteralPath $installedExtension) -and
        ((Get-FileHash -LiteralPath $installedExtension).Hash -ne
         (Get-FileHash -LiteralPath (Join-Path $project 'clipstral.lua')).Hash)) {
        throw 'Une extension clipstral.lua différente existe déjà. Relancez avec -Force pour la remplacer.'
    }
    if ((Test-Path -LiteralPath $projectFile) -and
        ([System.IO.File]::ReadAllText($projectFile) -ne $project)) {
        throw 'Une autre installation existe déjà. Relancez avec -Force pour la remplacer.'
    }
}
New-Item -ItemType Directory -Force -Path $dataDir, $extensionsDir | Out-Null
[System.IO.File]::WriteAllText(
    $projectFile,
    $project,
    [System.Text.UTF8Encoding]::new($false)
)
Copy-Item -LiteralPath (Join-Path $project 'launch.cmd') -Destination (Join-Path $dataDir 'launch.cmd') -Force
Copy-Item -LiteralPath (Join-Path $project 'clipstral.lua') -Destination $installedExtension -Force
Write-Host 'Extension installée. Redémarrez VLC si nécessaire.'
