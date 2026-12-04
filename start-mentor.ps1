[CmdletBinding(DefaultParameterSetName = 'Start')]
param(
    [Parameter(ParameterSetName = 'Start')]
    [ValidateNotNullOrEmpty()]
    [string]$Prompt = 'Продолжить',
    [Parameter(Mandatory = $true, ParameterSetName = 'Check')]
    [switch]$Check,
    [Parameter(Mandatory = $true, ParameterSetName = 'Initialize')]
    [switch]$Initialize,
    [string]$CodexPath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSVersion.Major -ge 7) { $PSNativeCommandUseErrorActionPreference = $false }
$mentorRoot = $PSScriptRoot

$utf8 = New-Object System.Text.UTF8Encoding($false, $true)
$requiredFiles = @(
    'AGENTS.md', 'mentor.prompt.txt', 'README.md', 'curriculum.md',
    'lessons/01-first-request.md', 'lessons/02-context.md',
    'lessons/03-format.md', 'lessons/04-dialogue.md',
    'lessons/05-verification.md', 'lessons/06-tools.md',
    'lessons/07-materials.md', 'lessons/08-own-task.md',
    'examples/prompt-workbook.md', 'examples/tool-guide.md',
    'examples/session-note.md', 'templates/profile.md', 'templates/progress.md'
)
$memoryNames = @('profile.md', 'progress.md')

function Assert-MentorFile {
    param([string]$RelativePath)
    $fullPath = Join-Path $mentorRoot $RelativePath
    if (-not (Test-Path -LiteralPath $fullPath -PathType Leaf)) {
        throw "Не найден файл: $RelativePath. Восстановите его из полной копии проекта."
    }
    try {
        $content = $utf8.GetString([System.IO.File]::ReadAllBytes($fullPath)).TrimStart([char]0xFEFF)
    } catch {
        throw "Файл не читается как UTF-8: $RelativePath. Сохраните копию и восстановите кодировку."
    }
    if ([string]::IsNullOrWhiteSpace($content)) {
        throw "Файл пуст: $RelativePath. Восстановите содержимое; существующие записи не заменены."
    }
}

function Initialize-MentorMemory {
    $memoryPath = Join-Path $mentorRoot 'memory'
    if (-not (Test-Path -LiteralPath $memoryPath)) {
        New-Item -Path $memoryPath -ItemType Directory | Out-Null
    }
    foreach ($memoryName in $memoryNames) {
        $targetPath = Join-Path $memoryPath $memoryName
        if (-not (Test-Path -LiteralPath $targetPath)) {
            $sourcePath = Join-Path (Join-Path $mentorRoot 'templates') $memoryName
            # CreateNew не позволяет заменить файл, появившийся параллельно.
            $newFile = [System.IO.File]::Open($targetPath, 'CreateNew', 'Write', 'None')
            try {
                $bytes = [System.IO.File]::ReadAllBytes($sourcePath)
                $newFile.Write($bytes, 0, $bytes.Length)
            } finally {
                $newFile.Dispose()
            }
            Write-Output "Создана пустая учебная память: memory/$memoryName"
        }
    }
}

function Resolve-MentorCodex {
    if ($CodexPath) {
        if (-not (Test-Path -LiteralPath $CodexPath -PathType Leaf)) {
            throw 'По параметру -CodexPath не найден файл codex.exe.'
        }
        $resolvedPath = (Resolve-Path -LiteralPath $CodexPath).ProviderPath
        if ([System.IO.Path]::GetExtension($resolvedPath) -ine '.exe') {
            throw 'Для -CodexPath нужен исполняемый .exe, а не командный файл или скрипт.'
        }
        return $resolvedPath
    }
    $codexCommand = Get-Command codex.exe -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($codexCommand) { return $codexCommand.Source }
    if ($env:LOCALAPPDATA) {
        $codexBin = Join-Path $env:LOCALAPPDATA 'OpenAI\Codex\bin'
        if (Test-Path -LiteralPath $codexBin -PathType Container) {
            $candidate = Get-ChildItem -LiteralPath $codexBin -Filter codex.exe -Recurse -File |
                Sort-Object LastWriteTime -Descending |
                Select-Object -First 1
            if ($candidate) { return $candidate.FullName }
        }
    }
    throw 'Codex.exe не найден. Откройте папку в приложении Codex или укажите путь: .\start-mentor.ps1 -CodexPath ''C:\путь\codex.exe''. Инструкции также можно перенести в другой AI-чат по README.md.'
}

try {
    foreach ($relativeFile in $requiredFiles) { Assert-MentorFile $relativeFile }
    if ($Initialize) {
        Initialize-MentorMemory
        foreach ($memoryName in $memoryNames) { Assert-MentorFile "memory/$memoryName" }
        Write-Output 'OK: учебная память подготовлена. Существующие записи сохранены. Модель не запускалась.'
        exit 0
    }
    # Разрешения, модель и учётная запись берутся из настройки самого Codex.
    $resolvedCodex = Resolve-MentorCodex
    if (-not $Check) { Initialize-MentorMemory }
    foreach ($memoryName in $memoryNames) {
        $memoryFile = "memory/$memoryName"
        if (-not (Test-Path -LiteralPath (Join-Path $mentorRoot $memoryFile))) {
            throw "Нет $memoryFile. Для новой копии выполните .\start-mentor.ps1 -Initialize. Режим -Check ничего не создаёт."
        }
        Assert-MentorFile $memoryFile
    }
    if ($Check) {
        Write-Output 'OK: инструкции, восемь уроков, примеры, шаблоны и память найдены и читаются как UTF-8.'
        Write-Output "OK: Codex найден: $resolvedCodex"
        Write-Output 'Проверка завершена без запуска Codex и обращения к модели. Учётная запись и соединение не проверялись.'
        exit 0
    }
    $initialPrompt = "Прочитай AGENTS.md, mentor.prompt.txt, memory/profile.md и memory/progress.md в папке проекта. Действуй как мой персональный наставник по работе с AI. Используй сохранённое место продолжения; не начинай заново без моей просьбы. Мой запрос: $Prompt"
    # Вызываем .exe напрямую, без Invoke-Expression, cmd и текстовой сборки команды.
    # В Windows PowerShell 5.1 встроенные кавычки требуют экранирования для native argv.
    if ($PSVersionTable.PSVersion.Major -lt 7) {
        $initialPrompt = [regex]::Replace($initialPrompt, '(\\*)"', '$1$1\"')
        $initialPrompt = [regex]::Replace($initialPrompt, '(\\+)$', '$1$1')
    }
    $codexArgs = @('--cd', $mentorRoot, '--no-alt-screen', '--', $initialPrompt)
    & $resolvedCodex @codexArgs
    $codexExitCode = $LASTEXITCODE
    if ($codexExitCode -ne 0) {
        [Console]::Error.WriteLine('Codex завершился с ошибкой. Проверьте сообщение выше, вход в учётную запись и соединение. Повторите запуск или используйте чат проекта в приложении.')
    }
    exit $codexExitCode
} catch {
    [Console]::Error.WriteLine("Наставник не запущен: $($_.Exception.Message)")
    exit 1
}

