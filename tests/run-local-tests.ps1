[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSVersion.Major -ge 7) { $PSNativeCommandUseErrorActionPreference = $false }
$mentorRoot = Split-Path -Parent $PSScriptRoot
$previousEncoding = [Environment]::GetEnvironmentVariable('PYTHONIOENCODING', 'Process')
Push-Location -LiteralPath $mentorRoot
try {
    $env:PYTHONIOENCODING = 'utf-8'
    $pythonCommand = Get-Command py -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    $pythonArguments = @('-3', 'scripts/local-entry.py', 'tests')
    if (-not $pythonCommand) {
        $pythonCommand = Get-Command python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        $pythonArguments = @('scripts/local-entry.py', 'tests')
    }
    if (-not $pythonCommand) { throw 'Нужен Python 3.11 или новее. Модель для тестов не требуется.' }
    & $pythonCommand.Source @pythonArguments
    if ($LASTEXITCODE -ne 0) { throw 'Проверки локального наставника не пройдены.' }
} finally {
    [Environment]::SetEnvironmentVariable('PYTHONIOENCODING', $previousEncoding, 'Process')
    Pop-Location
}
