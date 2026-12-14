# Как создать чат-проект AGPK

Это руководство для владельца нового проекта. Файлы в `docs/` остаются в исходном репозитории. На машине разработчика понадобятся Git, Python 3.12, PowerShell 7.3+ и проверенный ZIP AGPK. Работа ведётся локально. Установка не меняет удалённый репозиторий продукта.

Для нескольких проектов в одном репозитории см. [сборку общего каталога и восстановление рабочей ветки](project-catalog.md).

## 1. Определите исходные факты

До установки основная модель читает поручение, требования владельца, код и тесты. Для каждого факта укажите стабильный ID, область действия, источник и версию. Разделите четыре случая.

| Вид | Пример для счётчика | Действие |
|---|---|---|
| Аксиома | Входное значение целое, начальное значение неотрицательно | Запишите источник этого допущения. Ограничьте доказательство этой областью. |
| Требование | За одну операцию значение должно строго вырасти | Свяжите с функцией и наблюдаемым контрактом. |
| Гипотеза | Счётчик не достигнет предела типа | Оставьте открытой до проверки границ или уточнения модели. |
| Свидетельство | На коммите X тест вернул 4 для входа 3 | Сохраните команду, результат и ревизию. Один пример не доказывает общее свойство. |

Ищите противоречия между посылками, проверяйте достижимый пример и контрпример при ослаблении правила. Не добавляйте желаемый вывод в список аксиом. Если для машинного целого возможен переполняющий вход, опишите поведение на границе или сузьте область с обоснованием. При замене требования сохраните прежнюю формулировку, причину и связь версий. Не выдавайте предложение модели за решение владельца.

## 2. Создайте отдельный журнал

Ниже один сквозной пример для новой пустой области. Выполняйте блоки в одном окне из корня исходников AGPK. Подставьте пути. В каталоге пакетов лежит `<sha256>.zip`, рядом доступен итоговый `result.json` полной проверки. Источником доверия служит отчёт проверенной сборки. Проверяйте его происхождение отдельно от архива. Для существующего журнала следуйте [порядку обновления и восстановления](../infrastructure/deploy/knowledge/local-package.md).

```powershell
$base = 'C:/Work/NewCounter'
$releaseDir = 'C:/Kits/AGPK'
$reportFile = 'C:/Kits/AGPK/result.json'
$product = 'C:/Work/Counter'
$project = 'counter-lab'
```

Пример создаёт локальный журнал без удалённого репозитория. Для продукта нужен существующий Git-репозиторий с коммитом и одним HTTPS-адресом `origin` без секретов. Скрипт рассчитан на первый проект без прежнего снимка графа. Для продукта с локальным `origin` предусмотрена отдельная [привязка локальной идентичности](../infrastructure/deploy/knowledge/product-controls.md#products-with-a-local-git-identity). В таком варианте в графе указывают идентификатор `agpk-local`, а проверку адреса в примере нужно адаптировать. Убедитесь, что автор локальных коммитов настроен в Git.

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$report = Get-Content -LiteralPath $reportFile -Raw | ConvertFrom-Json
$pin = $report.package
if ($report.qualified -isnot [bool] -or -not $report.qualified -or $report.profile -cne 'release' -or
    $report.status -cne 'passed' -or $pin.kind -cne 'architecture' -or
    $report.commit -cnotmatch '^(?:[a-f0-9]{40}|[a-f0-9]{64})$' -or $pin.sourceCommit -cne $report.commit -or $pin.sha256 -cnotmatch '^[a-f0-9]{64}$') { throw 'Check release evidence' }
$archive = Join-Path $releaseDir ($pin.sha256 + '.zip')
if ((Get-FileHash -LiteralPath $archive).Hash -ne $pin.sha256) { throw 'Wrong ZIP' }
if (Test-Path -LiteralPath $base) { throw 'Use a fresh workspace' }
$repo = git -C $product remote get-url origin
$revision = git -C $product rev-parse HEAD
if ($repo -cnotmatch '^https://[a-z0-9.-]+/[A-Za-z0-9_./-]+$') { throw 'Check origin' }
$store = Join-Path $base 'journal'
$root = Join-Path $base 'session'
$kit = Join-Path $base 'kit'
$pinFile = Join-Path $base 'architecture.json'
Expand-Archive -LiteralPath $archive -DestinationPath $kit
$pin | ConvertTo-Json | Set-Content -Encoding utf8NoBOM $pinFile
$tools = Join-Path $kit 'infrastructure/deploy/tools'
git init --initial-branch=main $store
git -C $store commit --allow-empty -m 'Initialize journal storage'
python "$tools/package_runtime.py" convert --repo $store --release-dir $releaseDir --architecture $pinFile
git -C $store commit -m 'Select the verified toolkit'
python "$tools/init-project.py" --journal-store $store --release-dir $releaseDir --root $root --id $project --name 'Counter Lab' --adapter codex --formal-tools install
$journal = Join-Path $root 'wt-journal'
Set-Location -LiteralPath $journal
$tools = Join-Path $journal 'infrastructure/deploy/tools'
$projectDir = Join-Path $journal "projects/$project"
$local = Join-Path $root 'local'
git branch --show-current
python "$tools/formal-verify.py" --shared --commit HEAD --mode auto --strict
```

Ожидаются ветка `projects/counter-lab` и результат `proved` общей проверки. Установщик готовит Dolt и Z3. На автономной машине заранее подготовьте [Dolt](../infrastructure/deploy/components/required.md) и [Z3, Lean и их привязки](../infrastructure/deploy/components/recommended.md) из проверенных файлов. Для отключённого решателя результат проверки нельзя считать доказательством.

Журнал хранит решения, документы, свидетельства и ссылки на файлы. Координирующий граф хранит отношения в Dolt. Git журнала фиксирует версию Dolt в `index/dolt-head.json` и версии продуктов в `index/graph-sources.json`. Репозиторий продукта хранит его код и собственный граф. Файл `local/graph-bindings/<проект>.json` связывает ID с каталогами только на этой машине. В подпапке проекта заполните `AI.md` назначением, источниками фактов, продуктами, командами тестов и границами ответственности.

## 3. Занесите первую цепочку в граф

Пример ниже описывает математический счётчик. Используйте его на учебной копии. Для своего приложения замените все утверждения, идентификаторы, модель и ссылки по результатам шага 1. Граф рабочего решения должен вести от требования через контракт к проверке.

```powershell
$k = Join-Path $projectDir 'knowledge'
New-Item -ItemType Directory -Force "$k/formal","$local/graph-bindings" | Out-Null
@'
# Counter increment
The example assumes a nonnegative mathematical integer n and defines next as n + 1.
The required observable is next > n. Machine overflow and application behavior are outside this model.
'@ | Set-Content -Encoding utf8NoBOM "$k/counter.md"
@'
{"version":1,"entries":[
  {"id":"counter-growth","kind":"requirement","document":"knowledge/counter.md"},
  {"id":"strict-growth","kind":"obligation","document":"knowledge/counter.md","dependsOn":["counter-growth"]}
]}
'@ | Set-Content -Encoding utf8NoBOM "$k/requirements.json"
'{"version":1,"requirement":"counter-growth","obligation":"strict-growth","model":"knowledge/formal/growth.smt2"}' | Set-Content -Encoding utf8NoBOM "$k/growth.json"
@'
(declare-const n Int)
(declare-const next Int)
(assert (>= n 0))
(assert (= next (+ n 1)))
(assert (> next n))
'@ | Set-Content -Encoding utf8NoBOM "$k/formal/growth.smt2"
'{"version":1,"claims":[{"id":"strict-growth","knowledge":"knowledge/counter.md","model":"growth.smt2"}]}' | Set-Content -Encoding utf8NoBOM "$k/formal/claims.json"
@"
{"version":1,"nodes":[
  {"id":"counter","kind":"product","payload":{"title":"Counter","repository":"$repo"}},
  {"id":"increment","kind":"feature","payload":{"title":"Increment","state":"planned"}},
  {"id":"counter-growth","kind":"requirement","payload":{"entry":"counter-growth"}},
  {"id":"growth-rule","kind":"contract","payload":{"title":"Growth","path":"knowledge/growth.json"}},
  {"id":"strict-growth","kind":"obligation","payload":{"entry":"strict-growth"}}
],"edges":[
  {"relation":"belongs-to","source_id":"increment","target_id":"counter"},
  {"relation":"specifies","source_id":"counter-growth","target_id":"increment"},
  {"relation":"defines","source_id":"counter-growth","target_id":"growth-rule"},
  {"relation":"checked-by","source_id":"growth-rule","target_id":"strict-growth"}
]}
"@ | Set-Content -Encoding utf8NoBOM "$local/initial-graph.json"
python "$tools/dependency-graph.py" apply "$local/initial-graph.json"
python "$tools/dependency-graph.py" trace strict-growth
python "$tools/federated-graph.py" manifest --product counter fragments $revision | Set-Content -Encoding utf8NoBOM "$projectDir/index/graph-sources.json"
@{counter=(Resolve-Path -LiteralPath $product).Path} | ConvertTo-Json | Set-Content -Encoding utf8NoBOM "$local/graph-bindings/$project.json"
python "$tools/save.py" --local-only 'Record counter premises and acceptance obligation'
python "$tools/formal-verify.py" --commit HEAD --mode auto --strict --save-receipt
python "$tools/federated-graph.py" refresh
python "$tools/federated-graph.py" origin increment
python "$tools/federated-graph.py" products
```

Z3 проверяет совместность всех посылок до последнего `assert` и выводимость последнего утверждения. Файл `growth.json` описывает учебную проверку SMT. Для разработки со штатной приёмкой требуется [полный контракт продукта](../infrastructure/deploy/knowledge/product-controls.md).

На одноразовой учебной копии выполните отрицательный контроль. Он меняет формулу, проверяет ожидаемый `counterexample`, восстанавливает исходные байты и заново проверяет доказательство. На время этой проверки исключите параллельную правку файла. При `inconsistent` пересмотрите сами посылки.

```powershell
$model = Join-Path $k 'formal/growth.smt2'
$original = [IO.File]::ReadAllBytes($model)
$expected = (Get-FileHash -LiteralPath $model).Hash
$failureMode = $PSNativeCommandUseErrorActionPreference
try {
    $control = [Text.Encoding]::UTF8.GetString($original).Replace('(+ n 1)', 'n')
    [IO.File]::WriteAllText($model, $control)
    $PSNativeCommandUseErrorActionPreference = $false
    $output = python "$tools/formal-verify.py" --mode auto --strict
    $code = $LASTEXITCODE
    $negative = $output | ConvertFrom-Json
    if ($code -ne 1 -or $negative.status -ne 'counterexample') { throw 'Unexpected control result' }
    $negative | ConvertTo-Json -Depth 16
} finally {
    $PSNativeCommandUseErrorActionPreference = $failureMode
    [IO.File]::WriteAllBytes($model, $original)
}
if ((Get-FileHash -LiteralPath $model).Hash -ne $expected) { throw 'Failed to restore input' }
python "$tools/formal-verify.py" --mode auto --strict
git status --porcelain
```

Пока у продукта нет собственных фрагментов, список продуктов покажет `pinned-without-fragments`. Для переноса узлов в продукт примените [prepare-product и snapshot](../infrastructure/deploy/knowledge/distributed-graph.md). Сохраните снимок в `docs/development/graph-snapshot.json` продукта и внесите его новый коммит, режим `snapshot` и полученную делегацию в манифест журнала. Для второго продукта добавьте собственный узел, привязку и запись манифеста. Межпродуктовые связи добавляйте в `links`. После сохранения повторите `refresh` и проверьте `origin` и `path` для известной связи. Локальную опубликованную проекцию можно собрать заново из этих версий.

## 4. Подключите локальные модели и проверьте исполнение

Основная модель готовит задание, отбирает факты и принимает итоговое решение. Локальный исследователь предлагает связи и доказательство, Lean проверяет его, разработчик предлагает правки, критик проверяет результат. Храните веса, исполняемые файлы и абсолютные пути вне Git. Действующую привязку можно использовать повторно без изменения настроек других чатов.

```powershell
$modelDir = Join-Path $local 'models'
New-Item -ItemType Directory -Force $modelDir | Out-Null
python "$tools/local-agents.py" plan-install --directory $modelDir
```

1. По рецепту `infrastructure/deploy/profiles/local-agents-pilot.json` проверьте доступные ресурсы, загрузите указанные веса и нативный llama.cpp, проверьте SHA-256. Установите соответствующую версию Lean со стандартной библиотекой.
2. Создайте три [привязки ролей](../infrastructure/deploy/knowledge/local-agents.md#install-or-move-to-another-machine). Каждая указывает профиль, модель и все её файлы, runtime и библиотеки, размещение, ресурсы и режимы. В `host.json` укажите `version: 1`, объект `lean` с полями `path`, `sha256` и объект `bindings` с абсолютными путями к JSON для `researcher`, `developer`, `critic`. Храните файл в `local/` или используйте путь к проверенной привязке машины.
3. Проверьте конфигурацию, затем выполните небольшое реальное задание на чистой копии продукта. Файл задания готовит основная модель по [контракту запуска](../infrastructure/deploy/knowledge/local-agents.md#run-and-review). В нём обязательны коммит продукта, Git/Dolt журнала для сохранения квитанции, область графа, разрешённые файлы, цель Lean и отрицательный контроль.

```powershell
$binding = Join-Path $local 'host.json'
python "$tools/local-agents.py" doctor --host $binding
$taskFile = Join-Path $local 'task.json'
python "$tools/local-agents.py" run --task $taskFile --checkout $product --runs "$local/runs" --host $binding
```

Проверьте `receipt.json`, отрицательный контроль Lean, предложенные файлы и замечания критика. `doctor` проверяет конфигурацию. Реальный запуск подтверждают квитанции стадий. `pending-review` означает, что решение основной модели ещё впереди.

## 5. Проверьте первый рабочий ход

Откройте каталог `session` как корень чат-проекта. Прочитайте его `AGENTS.md`, карту проекта и [порядок подключения мониторинга](../infrastructure/deploy/knowledge/cycle-supervisor.md). Проверьте доверие хукам в этом клиенте. Для работы с кодом пройдите [регистрацию и проверки продукта](../infrastructure/deploy/knowledge/product-controls.md). Наличие узла графа само по себе не регистрирует исполняемые процедуры.

В первом ходе сверьте `AGPK ["graph-context","counter"]` с ID и ревизиями проекта. После работы сохраните фактический итог через `AGPK ["graph-result","counter","<полный SHA продукта>","<проверенный результат>"]`. Сохраните журнал локально, повторите запрос результата и проверьте `persistence: saved`. В `AGPK ["graph-activity"]` проверьте порядок получения контекста, работы и записи. Монитор видит доставку контекста и действия инструментов. Понимание запроса проверяет основная модель.

Для восстановления понадобятся ZIP, коммиты продуктов и журнала, соответствующая история Dolt, резервные копии черновиков и настройки машины. Репетицию восстановления выполняйте в отдельном каталоге. Сравните Git, Dolt, происхождение узлов и результат контрольной проверки.

## 6. Если нужно передать работу

### Журнал

В пакетной установке `save.py "описание"` сохраняет журнал и контрольную точку Dolt локально. Для обмена настройте [общий для Git и Dolt адрес `origin`](../infrastructure/deploy/knowledge/local-package.md#journal-synchronization) в хранилище журнала. Сервер должен поддерживать специальные ссылки Dolt и резервирование проекта.

Для получения изменений выполните `save.py --pull`. Для отправки сохранённого журнала с разрешения владельца выполните `save.py --push`. Проверьте результат отправки в `local/save-state.json`. В `local/save-local-state.json` записан результат локального сохранения.

### Продукт

При разрешённой отправке [хук продукта](../infrastructure/deploy/knowledge/product-controls.md#development-branches-and-delivery-evidence) проверяет каждую целевую ветку и тег. По умолчанию в `develop` и другие рабочие ветки можно отправить несколько коммитов черновика. Такая отправка не подтверждает выпуск. Поле `developmentBranches` сужает список рабочих веток.

Для `main`, `master`, всех тегов и веток вне заданного списка нужна сохранённая проверка конечного коммита. Если его единственное изменение — файл `docs/development/graph-snapshot.json`, в манифесте журнала укажите режим `snapshot`, SHA этого коммита в `commit` и SHA его единственного непосредственного родителя в `implementationCommit`. Проверки реализации должны относиться к этому родителю. Для отдельной проверки диапазона используйте `product-gate.py verify` с параметром `--base`.
