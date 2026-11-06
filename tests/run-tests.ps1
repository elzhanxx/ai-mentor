[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$mentorRoot = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $mentorRoot
try {
    & (Join-Path $PSScriptRoot 'run-local-tests.ps1')
    $mentorParseErrors = $null
    $mentorTokens = $null
    [System.Management.Automation.Language.Parser]::ParseFile(
        (Join-Path $mentorRoot 'start-mentor.ps1'), [ref]$mentorTokens, [ref]$mentorParseErrors
    ) | Out-Null
    if ($mentorParseErrors) { throw ($mentorParseErrors | Out-String) }
    Write-Output 'OK: синтаксис Windows-запуска.'
} finally {
    Pop-Location
}
