# Единая точка, где скрипт узнаёт все пути.
# теги: пути, инструменты
#
#   . "$PSScriptRoot\paths.ps1"
#   $Paths.Root  $Paths.Project  $Paths.ProjectId  $Paths.Repo  $Paths.RepoProject  $Paths.Tools
#   $Paths.Index  $Paths.Knowledge  $Paths.History  $Paths.Chats  $Paths.Local  $Paths.Db  $Paths.Dev
#
# Раскладка выводится от расположения файла: <корень>\<репо>\infrastructure\deploy\tools\paths.ps1.
# <корень> - корень чат-проекта, НЕ под git: копия общей карты CLAUDE.md, <проект> (папка проекта
# Claude Code: CLAUDE.md, .claude), <репо> (рабочее дерево ai-project-meta: CLAUDE.md и admin из main,
# <id> - журнал активного проекта), local (временное, неверсионируемое), dev (разработка
# под своим git). Активный проект - ключ projectId в local\paths.json, иначе ветка git projects/<id>,
# иначе единственный журнал в дереве, иначе имя папки проекта. Предметной области здесь нет: свои пути проект добавляет файлом
# projects\<id>\tools\paths_ext.ps1 - он подключается последним и кладёт ключи в тот же $Global:Paths.

$toolsDir    = $PSScriptRoot
$deployDir   = Split-Path -Parent $toolsDir
$repoDir     = Split-Path -Parent (Split-Path -Parent $deployDir)
$adminDir    = Join-Path $repoDir 'infrastructure\admin'
$rootDir     = Split-Path -Parent $repoDir
$localDir    = Join-Path $rootDir 'local'
$service     = 'local', 'dev', 'store', (Split-Path -Leaf $repoDir)
if (-not (Test-Path -LiteralPath $localDir)) { New-Item -ItemType Directory -Path $localDir -Force | Out-Null }

$configPath = Join-Path $localDir 'paths.json'
# Только архитектурные ключи: предметные читает расширение проекта, своими умолчаниями.
$defaults = [ordered]@{
    appFolder  = ''
    projectId  = ''
    python     = 'python'
}
if (-not (Test-Path -LiteralPath $configPath)) {
    $defaults | ConvertTo-Json | Set-Content -LiteralPath $configPath -Encoding UTF8
}
$cfg = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
# Умолчания доливаем в прочитанное: у файла, написанного прежней версией, ключа может не быть,
# и тогда $cfg.python молча стал бы $null - в отличие от python-реализации, где словари сливаются.
foreach ($k in $defaults.Keys) {
    if (-not $cfg.PSObject.Properties[$k] -or $null -eq $cfg.$k -or '' -eq $cfg.$k) {
        $cfg | Add-Member -NotePropertyName $k -NotePropertyValue $defaults[$k] -Force
    }
}

# папка проекта Claude Code: где лежит CLAUDE.md
$projectDir = $rootDir
if ($cfg.appFolder -and (Test-Path -LiteralPath (Join-Path $rootDir $cfg.appFolder))) {
    $projectDir = Join-Path $rootDir $cfg.appFolder
} elseif (Test-Path -LiteralPath (Join-Path $rootDir 'CLAUDE.md')) {
    $projectDir = $rootDir      # обычный случай: корень и есть папка проекта
} else {
    $hit = Get-ChildItem -LiteralPath $rootDir -Directory | Where-Object {
        $_.Name -notin $service -and -not $_.Name.StartsWith('.') -and
        (Test-Path -LiteralPath (Join-Path $_.FullName 'CLAUDE.md')) } |
        Sort-Object Name | Select-Object -First 1
    if ($hit) { $projectDir = $hit.FullName }
}

# активный проект: projectId из конфига, иначе ветка git (кроме main), иначе имя папки проекта
$branch = ''
$gitPath = Join-Path $repoDir '.git'
$gitHead = Join-Path $gitPath 'HEAD'
if (Test-Path -LiteralPath $gitPath -PathType Leaf) {
    $gd = ((Get-Content -LiteralPath $gitPath -Raw) -replace '^\s*gitdir:\s*', '').Trim()
    if (-not [IO.Path]::IsPathRooted($gd)) { $gd = Join-Path $repoDir $gd }
    $gitHead = Join-Path $gd 'HEAD'
}
if (Test-Path -LiteralPath $gitHead) {
    $h = (Get-Content -LiteralPath $gitHead -Raw).Trim()
    if ($h -like 'ref: refs/heads/*') { $branch = $h.Substring(16) }
}
$projectId = ''
if ($cfg.PSObject.Properties['projectId'] -and $cfg.projectId) { $projectId = $cfg.projectId }
elseif ($branch -like 'projects/*') { $projectId = $branch.Substring(9) }
elseif ($branch -and $branch -ne 'main' -and -not $branch.Contains('/')) { $projectId = $branch }  # прежняя раскладка
if (-not $projectId) {
    # Ветка другого рода (облачная сессия claude/...) id не несёт: журнал в дереве такой ветки
    # один - папка верхнего уровня со своим CLAUDE.md, - он и активный. Журнал, пришедший с main
    # (repo-admin с 28.09.2026), не свой: иначе сессия от main писала бы в чужой проект.
    $inMain = @(& git -C $repoDir ls-tree -d --name-only origin/main projects/ 2>$null)
    if ($LASTEXITCODE -ne 0) { $inMain = @(& git -C $repoDir ls-tree -d --name-only main projects/ 2>$null) }
    $inMain += @(& git -C $repoDir ls-tree -d --name-only origin/main 2>$null)
    if ($LASTEXITCODE -ne 0) { $inMain += @(& git -C $repoDir ls-tree -d --name-only main 2>$null) }
    $inMain = @($inMain | ForEach-Object { $_ -replace '^projects/', '' })
    $journals = @(Get-ChildItem -LiteralPath (Join-Path $repoDir 'projects') -Directory | Where-Object {
        $_.Name -notin (@('admin', 'deploy') + $service + $inMain) -and -not $_.Name.StartsWith('.') -and
        ((Test-Path -LiteralPath (Join-Path $_.FullName 'CLAUDE.md')) -or (Test-Path -LiteralPath (Join-Path $_.FullName 'AI.md'))) })
    if ($journals.Count -eq 1) { $projectId = $journals[0].Name }
    else { $projectId = (Split-Path -Leaf $projectDir).ToLower().Replace(' ', '-') }
}
if ($projectId -notmatch '^[a-z0-9][a-z0-9-]*$' -or $projectId -in @('admin','deploy','infrastructure','projects','local','dev','store')) { throw 'неверный id чат-проекта' }
if ((Test-Path -LiteralPath (Join-Path $repoDir "$projectId/AI.md")) -or (Test-Path -LiteralPath (Join-Path $repoDir "$projectId/CLAUDE.md"))) { throw 'обнаружен прежний журнал; требуется отдельная миграция' }
$repoProject = Join-Path (Join-Path $repoDir 'projects') $projectId
foreach ($journalPath in @((Join-Path $repoDir 'projects'), $repoProject)) {
    if (Test-Path -LiteralPath $journalPath) {
        if ((Get-Item -LiteralPath $journalPath -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'журнал не должен ссылаться на другую папку' }
    }
}     # журнал активного проекта: всё его версионируемое

$Global:Paths = [ordered]@{
    Root           = $rootDir
    Project        = $projectDir
    ProjectId      = $projectId

    Repo           = $repoDir
    Admin          = $adminDir
    AdminTools     = Join-Path $adminDir 'tools'
    Deploy         = $deployDir
    DeployTools    = $toolsDir
    DeployKnowledge = Join-Path $deployDir 'knowledge'
    AdminKnowledge = Join-Path $adminDir 'knowledge'
    RepoProject    = $repoProject
    Tools          = Join-Path $repoProject 'tools'
    Index          = Join-Path $repoProject 'index'
    Knowledge      = Join-Path $repoProject 'knowledge'
    History        = Join-Path $repoProject 'history'
    Chats          = Join-Path $repoProject 'chats'

    Local          = $localDir
    IndexData      = Join-Path $localDir 'index'
    Db             = Join-Path $localDir 'index\index.db'
    Scratch        = Join-Path $localDir 'scratch'
    LocalChats     = Join-Path $localDir 'chats'
    LocalHistory   = Join-Path $localDir 'history'

    Dev            = Join-Path $rootDir 'dev'

    Python         = $cfg.python
}

foreach ($d in $Global:Paths.Scratch, $Global:Paths.IndexData, $Global:Paths.LocalChats, $Global:Paths.LocalHistory) {
    if (-not (Test-Path -LiteralPath $d)) { New-Item -ItemType Directory -Path $d -Force | Out-Null }
}

# Предметные пути проекта - последними, в тот же $Global:Paths. Их отсутствие не ошибка:
# архитектурные пути работают и без расширения.
$extPs1 = Join-Path $repoProject 'tools\paths_ext.ps1'
if (Test-Path -LiteralPath $extPs1) {
    try { . $extPs1 } catch { Write-Warning "paths_ext.ps1 не подключён: $_" }
}
