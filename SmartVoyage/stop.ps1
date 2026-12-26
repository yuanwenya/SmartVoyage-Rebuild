param([switch]$StopLocalMySQL)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
. (Join-Path $PSScriptRoot 'services.ps1')

Push-Location -LiteralPath $Parent
try {
    $guard = [IO.File]::Open("$Runtime\services.lock",'OpenOrCreate','ReadWrite','None')
    $names = @($Services.Keys)
    [array]::Reverse($names)
    foreach ($name in $names) { Stop-VoyageService $name }
    if (Test-Path -LiteralPath $WebRecord) { Remove-Item -LiteralPath $WebRecord }
    if ($StopLocalMySQL) { Stop-VoyageMySQL }
    Write-Host 'SmartVoyage application processes stopped. Compose and external MySQL unchanged.'
} finally {
    if ($guard) { $guard.Dispose() }
    Pop-Location
}
