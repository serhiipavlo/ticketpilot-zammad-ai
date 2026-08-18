# TicketPilot launcher. Started by the desktop shortcut.
#   .\start.ps1              -> interactive menu
#   .\start.ps1 -Action all  -> panel + Zammad, no menu

param([ValidateSet("", "panel", "all", "zammad", "e2e", "baseline", "regen", "report",
                   "stop", "check", "reset", "inbox", "watch", "llm", "llmeval",
                   "shadow", "shadowreport", "ab")]
      [string]$Action = "",
      [switch]$KeepOpen)

$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}

$Root    = Split-Path -Parent $PSScriptRoot
$DataDir = Join-Path $Root "data"
$Zammad  = Join-Path $Root "zammad-docker-compose"
$Port    = 8765
$PanelUrl  = "http://127.0.0.1:$Port"
$ZammadUrl = "http://localhost:8080"
$MailUrl   = "http://localhost:8025"

# Sandbox credentials. The single source of truth is AUTOWIZARD_JSON in
# zammad-docker-compose/.env — that is what Zammad itself uses to create the admin
# on first boot, and it is gitignored. Nothing is hardcoded here on purpose.
# Override with the TP_ZAMMAD_LOGIN / TP_ZAMMAD_PASS environment variables.
function Get-AutowizardUser {
    $envFile = Join-Path $Zammad ".env"
    if (-not (Test-Path $envFile)) { return $null }
    $line = Select-String -Path $envFile -Pattern '^AUTOWIZARD_JSON=(.+)$' | Select-Object -First 1
    if (-not $line) { return $null }
    try {
        $raw = [Text.Encoding]::UTF8.GetString(
            [Convert]::FromBase64String($line.Matches[0].Groups[1].Value.Trim()))
        return ($raw | ConvertFrom-Json).Users[0]
    } catch { return $null }
}

$AutoUser = Get-AutowizardUser
$ZamLogin = if ($env:TP_ZAMMAD_LOGIN) { $env:TP_ZAMMAD_LOGIN }
            elseif ($AutoUser) { $AutoUser.login } else { "admin@technova.test" }
$ZamPass  = if ($env:TP_ZAMMAD_PASS) { $env:TP_ZAMMAD_PASS }
            elseif ($AutoUser) { $AutoUser.password } else { $null }

function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }

function Test-Creds {
    if ($ZamPass) { return $true }
    Say "Пароль до Zammad не знайдено." "Yellow"
    Say "  Очікується AUTOWIZARD_JSON у zammad-docker-compose/.env (створюється при" "DarkGray"
    Say "  розгортанні пісочниці) або змінна оточення TP_ZAMMAD_PASS." "DarkGray"
    return $false
}

function Test-Port([int]$p) {
    $c = New-Object Net.Sockets.TcpClient
    try { $c.Connect("127.0.0.1", $p); $c.Close(); return $true }
    catch { return $false }
}

function Wait-Port([int]$p, [int]$seconds, [string]$what) {
    for ($i = 0; $i -lt $seconds; $i++) {
        if (Test-Port $p) { return $true }
        Start-Sleep -Seconds 1
    }
    Say "  $what не піднявся за $seconds с" "Yellow"
    return $false
}

# Native tools write progress to stderr; under ErrorActionPreference=Stop that would
# become a terminating error, so every docker call runs with it relaxed.
function Invoke-Native([scriptblock]$Block) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { & $Block } finally { $ErrorActionPreference = $prev }
}

function Test-Docker {
    Invoke-Native { docker ps 2>$null | Out-Null }
    return $?
}

function Invoke-Compose([string[]]$ComposeArgs) {
    Push-Location $Zammad
    try { Invoke-Native { & docker compose @ComposeArgs } } finally { Pop-Location }
}

function Ensure-Data {
    if (Test-Path (Join-Path $DataDir "manifest.json")) { return $true }
    Say "Датасету немає — генерую (це ~10 секунд)..." "Cyan"
    Push-Location $Root
    try { python -m datagen generate --out data } finally { Pop-Location }
    return (Test-Path (Join-Path $DataDir "manifest.json"))
}

function Start-Panel {
    if (-not (Ensure-Data)) { Say "Не вдалося згенерувати дані" "Red"; return }
    if (Test-Port $Port) {
        Say "Демо-панель вже працює на порті $Port" "DarkGray"
    } else {
        Say "Запускаю демо-панель..." "Cyan"
        $cmd = "Set-Location '$Root'; " +
               "`$host.UI.RawUI.WindowTitle = 'TicketPilot demo server (:$Port)'; " +
               "`$env:PYTHONIOENCODING='utf-8'; " +
               "python -m datagen serve --data data --port $Port"
        Start-Process powershell -ArgumentList "-NoExit", "-Command", $cmd | Out-Null
        if (-not (Wait-Port $Port 25 "Демо-панель")) { return }
    }
    Start-Process $PanelUrl
    Say "  панель: $PanelUrl" "Green"
}

function Start-Zammad {
    if (-not (Test-Path $Zammad)) {
        Say "Каталогу zammad-docker-compose немає — пропускаю" "Yellow"
        return
    }
    if (-not (Test-Docker)) {
        Say "Docker не запущено — стартую Docker Desktop (до хвилини)..." "Cyan"
        $dd = "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe"
        if (Test-Path $dd) { Start-Process $dd | Out-Null }
        for ($i = 0; $i -lt 40; $i++) {
            if (Test-Docker) { break }
            Start-Sleep -Seconds 3
        }
        if (-not (Test-Docker)) { Say "Docker так і не піднявся" "Red"; return }
    }
    Say "Піднімаю Zammad + Mailpit (перший старт — до 2 хвилин)..." "Cyan"
    Invoke-Compose @("up", "-d")
    if (Wait-Port 8080 180 "Zammad") {
        Start-Process $ZammadUrl
        Say "  Zammad:  $ZammadUrl  ($ZamLogin)" "Green"
        Say "  Mailpit: $MailUrl" "Green"
    }
}

function Stop-All {
    if (Test-Port $Port) {
        Say "Зупиняю демо-панель..." "Cyan"
        Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty OwningProcess -Unique |
            ForEach-Object { try { Stop-Process -Id $_ -Force } catch {} }
    }
    if ((Test-Path $Zammad) -and (Test-Docker)) {
        Say "Зупиняю Zammad..." "Cyan"
        Invoke-Compose @("stop")
    }
    Say "Зупинено. Дані та volumes збережено." "Green"
}

function Invoke-Regen {
    Say "Перегенерація датасету..." "Cyan"
    Push-Location $Root
    try {
        python -m datagen generate --out data
        Say "Готово. Перезапустіть демо-панель, щоб побачити нові дані." "Green"
    } finally { Pop-Location }
}

function Invoke-Report {
    Push-Location $Root
    try { python -m datagen report --data data } finally { Pop-Location }
}

function Invoke-E2E {
    if (-not (Test-Creds)) { return }
    if (-not (Test-Port 8080)) {
        Say "Zammad не запущено — стартую спершу його." "Yellow"
        Start-Zammad
        if (-not (Test-Port 8080)) { return }
    }
    Say "Прогін наскрізного сценарію (лист → тікет → чернетка → відповідь)..." "Cyan"
    Push-Location $Root
    try {
        $env:PYTHONIOENCODING = "utf-8"
        python scripts/e2e_demo.py --login $ZamLogin --password $ZamPass --data data
    } finally { Pop-Location }
}

function Invoke-Baseline {
    Push-Location $Root
    try {
        $env:PYTHONIOENCODING = "utf-8"
        python scripts/triage.py --eval --data data --limit 500
    } finally { Pop-Location }
}

# --- manual flow: clean stand -> a few real emails -> watcher ---------------
function Invoke-Reset {
    if (-not (Test-Creds)) { return }
    if (-not (Test-Port 8080)) { Say "Zammad не запущено." "Yellow"; return }
    Say "Буде видалено ВСІ тікети в Zammad, усю пошту і data/live." "Yellow"
    $ok = Read-Host "  Ввести 'так' для підтвердження"
    if ($ok.Trim().ToLower() -ne "так") { Say "  Скасовано." "DarkGray"; return }
    Push-Location $Root
    try {
        $env:PYTHONIOENCODING = "utf-8"
        python scripts/demo_reset.py --login $ZamLogin --password $ZamPass --yes
    } finally { Pop-Location }
}

function Invoke-Inbox {
    if (-not (Test-Creds)) { return }
    if (-not (Test-Port 8080)) {
        Say "Zammad не запущено — стартую спершу його." "Yellow"
        Start-Zammad
        if (-not (Test-Port 8080)) { return }
    }
    Push-Location $Root
    try {
        $env:PYTHONIOENCODING = "utf-8"
        python scripts/demo_inbox.py --login $ZamLogin --password $ZamPass
        python scripts/zammad_worker.py --login $ZamLogin --password $ZamPass --pass triage
    } finally { Pop-Location }
    Say "`n  Чернетки в Zammad. Борд: $PanelUrl/#/live" "Green"
}

function Invoke-LlmEval {
    Push-Location $Root
    try {
        $env:PYTHONIOENCODING = "utf-8"
        python scripts/triage_llm.py --eval --data data --limit 60
    } finally { Pop-Location }
}

function Invoke-LlmTriage {
    if (-not (Test-Creds)) { return }
    if (-not (Test-Port 8080)) { Say "Zammad не запущено." "Yellow"; return }
    Say "Тріаж локальною моделлю (перший тікет довший — модель вантажиться у VRAM)..." "Cyan"
    Push-Location $Root
    try {
        $env:PYTHONIOENCODING = "utf-8"
        python scripts/zammad_worker.py --login $ZamLogin --password $ZamPass `
            --engine llm --pass triage
    } finally { Pop-Location }
}

function Invoke-Ab {
    if (-not (Test-Creds)) { return }
    if (-not (Test-Port 8080)) { Say "Zammad не запущено." "Yellow"; return }
    Say "Тріаж у режимі A/B: двигуни чергуються за ticket_id (rules/llm по черзі —" "Cyan"
    Say "перший тікет довший, LLM-двигун вантажиться у VRAM)..." "Cyan"
    Push-Location $Root
    try {
        $env:PYTHONIOENCODING = "utf-8"
        python scripts/zammad_worker.py --login $ZamLogin --password $ZamPass `
            --engine ab --pass triage
    } finally { Pop-Location }
    Say "`n  Чернетки в Zammad, чергуючись за двигуном. Борд: $PanelUrl/#/live" "Green"
}

function Invoke-Shadow {
    if (-not (Test-Creds)) { return }
    if (-not (Test-Port 8080)) { Say "Zammad не запущено." "Yellow"; return }
    Say "Тіньовий прогін: другий двигун триажить ті самі тікети мовчки — нічого в" "Cyan"
    Say "Zammad не пишеться, лише data/live/shadow.jsonl." "Cyan"
    Push-Location $Root
    try {
        $env:PYTHONIOENCODING = "utf-8"
        python scripts/zammad_worker.py --login $ZamLogin --password $ZamPass --pass shadow
    } finally { Pop-Location }
}

function Invoke-ShadowReport {
    Push-Location $Root
    try {
        $env:PYTHONIOENCODING = "utf-8"
        python scripts/eval_shadow.py --data data
    } finally { Pop-Location }
}

function Invoke-Watch {
    if (-not (Test-Creds)) { return }
    if (-not (Test-Port 8080)) { Say "Zammad не запущено." "Yellow"; return }
    Say "Нагляд запущено в окремому вікні — не закривай його, поки працюєш." "Cyan"
    Start-Process powershell -ArgumentList @(
        "-NoExit", "-Command",
        "cd '$Root'; `$env:PYTHONIOENCODING='utf-8'; " +
        "python scripts/zammad_worker.py --login $ZamLogin --password '$ZamPass' --watch")
}

function Show-Status {
    $panel  = if (Test-Port $Port) { "працює" } else { "зупинена" }
    $zam    = if (Test-Port 8080)  { "працює" } else { "зупинений" }
    $data   = if (Test-Path (Join-Path $DataDir "manifest.json")) { "є" } else { "немає" }
    Say ""
    Say "  Демо-панель :$Port — $panel     Zammad :8080 — $zam     датасет — $data" "DarkGray"
}

function Show-Menu {
    while ($true) {
        Say ""
        Say "  TicketPilot" "White"
        Say "  ───────────────────────────────────────────────" "DarkGray"
        Say "   1  Демо-панель і черга звернень  (:$Port)"
        Say "   2  Все разом: панель + Zammad + Mailpit"
        Say "   3  Тільки Zammad + Mailpit       (:8080, :8025)"
        Say "   4  Наскрізний сценарій e2e   (лист → тікет → чернетка → відповідь)"
        Say "   5  Точність тріажу проти голд-міток"
        Say "   6  Перегенерувати датасет"
        Say "   7  Звіт по метриках у консолі"
        Say "   8  Зупинити все"
        Say "  ── ручний флоу ────────────────────────────────" "DarkGray"
        Say "   R  Очистити стенд (видалити всі тікети і пошту)"
        Say "   I  Надіслати 4 демо-листи і зробити тріаж"
        Say "   W  Увімкнути нагляд (реагує на твої відповіді)"
        Say "  -- локальна LLM ------------------------------" "DarkGray"
        Say "   N  Тріаж локальною моделлю (Ollama)"
        Say "   A  Тріаж у режимі A/B (двигуни чергуються)"
        Say "   L  Точність LLM-двигуна проти голд-міток"
        Say "   S  Тіньовий прогін (другий двигун мовчки)"
        Say "   T  Звіт: основний двигун проти тіньового"
        Say "   Q  Вихід"
        Show-Status
        $choice = Read-Host "`n  Вибір"
        switch ($choice.Trim().ToUpper()) {
            "1" { Start-Panel }
            "2" { Start-Panel; Start-Zammad }
            "3" { Start-Zammad }
            "4" { Invoke-E2E }
            "5" { Invoke-Baseline }
            "6" { Invoke-Regen }
            "7" { Invoke-Report }
            "8" { Stop-All }
            "R" { Invoke-Reset }
            "I" { Invoke-Inbox }
            "W" { Invoke-Watch }
            "N" { Invoke-LlmTriage }
            "A" { Invoke-Ab }
            "L" { Invoke-LlmEval }
            "S" { Invoke-Shadow }
            "T" { Invoke-ShadowReport }
            "Q" { return }
            ""  { }
            default { Say "  Немає такого пункту" "Yellow" }
        }
    }
}

try {
    switch ($Action) {
        "panel"  { Start-Panel }
        "zammad" { Start-Zammad }
        "all"    { Start-Panel; Start-Zammad }
        "e2e"      { Invoke-E2E }
        "baseline" { Invoke-Baseline }
        "regen"  { Invoke-Regen }
        "report" { Invoke-Report }
        "stop"   { Stop-All }
        "check"  { Show-Status }
        "reset"  { Invoke-Reset }
        "inbox"  { Invoke-Inbox }
        "watch"  { Invoke-Watch }
        "llm"     { Invoke-LlmTriage }
        "ab"      { Invoke-Ab }
        "llmeval" { Invoke-LlmEval }
        "shadow"       { Invoke-Shadow }
        "shadowreport" { Invoke-ShadowReport }
        default  { Show-Menu }
    }
} catch {
    Say "`nПомилка: $($_.Exception.Message)" "Red"
    if (-not $KeepOpen) { $KeepOpen = $true }
}

if ($KeepOpen) {
    Say ""
    Say "  Це вікно можна закрити — сервіси працюють окремо." "DarkGray"
    Read-Host "  Enter, щоб вийти" | Out-Null
}
