#requires -Version 7.0
<#
    Inject relational memory, rules, recent journal context, and the knowledge
    index. Windows port of session-start.sh.

    Every extraction rule, line limit, character cap and trim order below is
    taken from the bash original. Where a bash idiom has no direct PowerShell
    equivalent (awk ranges, sed address ranges) the comment names the line it
    replaces so the two can be diffed by hand.
#>

Set-StrictMode -Version Latest

# session-start.sh:2
if (-not [string]::IsNullOrEmpty($env:BEYIN_INVOKED_BY)) { exit 0 }

# session-start.sh:5-6
. (Join-Path $PSScriptRoot 'lib.ps1')

# session-start.sh:9-10
New-Item -ItemType Directory -Force -Path $script:BeyinStateDir -ErrorAction SilentlyContinue | Out-Null
Clear-BeyinSessionState

# session-start.sh:12-18 -- a fresh session resets its own start time and count,
# unconditionally. Both files are keyed by session, so this cannot clobber a
# concurrent session's state.
$raw = [Console]::In.ReadToEnd()
$key = Get-BeyinSessionKey -RawPayload $raw
# Başsız oturum (claude -p): oturum durumu yazılmaz.
if (-not [string]::IsNullOrEmpty($key) -and -not (Test-BeyinHeadless)) {
    try {
        Set-Content -LiteralPath (Join-Path $script:BeyinStateDir "session_start_time.$key") `
            -Value ([System.DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) -Encoding utf8NoBOM -ErrorAction SilentlyContinue
        Set-Content -LiteralPath (Join-Path $script:BeyinStateDir "prompt_count.$key") `
            -Value 0 -Encoding utf8NoBOM -ErrorAction SilentlyContinue
    }
    catch { }
}


function Get-BeyinFileLines {
    <# Read a file as an array of lines; empty array when missing or unreadable. #>
    param([Parameter(Mandatory)][string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return @() }
    try { return @(Get-Content -LiteralPath $Path -ErrorAction Stop) }
    catch { return @() }
}


# session-start.sh -- the newest session section ('## Session: ...' or
# '## <Title> — YYYY-MM-DD' / '## YYYY-MM-DD ...'), cut on a line
# boundary at a CHARACTER budget (not a line count), later sections
# contribute only their header line (capped at 16). Intro/title headings
# are ignored; the session header itself is always included and '## Previous'
# stops capture. A character budget is used because lines run 200-600 chars:
# a line cap either overflows the section or gets silently truncated, and the
# truncation flag is an error signal.
$prefsFile = Join-Path $script:BeyinStateDir 'preferences.json'
if (Test-Path -LiteralPath $prefsFile -PathType Leaf) {
    try {
        $prefs = Get-Content -LiteralPath $prefsFile -Raw -Encoding utf8 -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
        if ($prefs -is [pscustomobject]) {
            if ([string]::IsNullOrWhiteSpace($env:BEYIN_CONTEXT_MODE) -and $prefs.PSObject.Properties['mode']) {
                switch ("$($prefs.mode)".Trim()) {
                    'normal'   { $env:BEYIN_CONTEXT_MODE = 'resume' }
                    'ekonomik' { $env:BEYIN_CONTEXT_MODE = 'minimal' }
                    'manuel'   { $env:BEYIN_CONTEXT_MODE = 'manuel' }
                }
            }
            if ([string]::IsNullOrWhiteSpace($env:AI_PROJECT) -and [string]::IsNullOrWhiteSpace($env:PROJECT_NAME) -and $prefs.PSObject.Properties['default_project']) {
                $prefProject = "$($prefs.default_project)".Trim()
                if (-not [string]::IsNullOrEmpty($prefProject)) {
                    $env:AI_PROJECT = $prefProject
                }
            }
        }
    }
    catch { }
}

$resume = $env:BEYIN_CONTEXT_MODE -eq 'resume'
$manual = ($env:BEYIN_CONTEXT_MODE -eq 'manuel') -or ($env:BEYIN_CONTEXT_MODE -eq 'manual')
$lastSession = ''
$lastSessionPath = Join-Path $script:BeyinMemoryDir 'Last-Session.md'
$sessionHeadingPattern = '^## (?:Session:|.+ (?:\u2014|\u2013|-) [0-9]{4}-[0-9]{2}-[0-9]{2}(?:$|[^0-9])|[0-9]{4}-[0-9]{2}-[0-9]{2}(?:$|[^0-9]))'
$lines = @()
if ($resume) { $lines = Get-BeyinFileLines -Path $lastSessionPath }
if ($lines.Count) {
    $full = [System.Collections.Generic.List[string]]::new()
    $rest = [System.Collections.Generic.List[string]]::new()
    $section = 0
    $active = $false
    $budget = 1800
    $used = 0
    foreach ($line in $lines) {
        if ($active -and $line -match '^## Previous') { break }
        $isSession = ($line -notmatch '^## Previous') -and ($line -match $sessionHeadingPattern)
        if ($isSession) { $active = $true; $section++ }
        if (-not $active) { continue }
        if ($section -le 1) {
            if ($used -gt 0 -and ($used + $line.Length + 1) -gt $budget) { break }
            [void]$full.Add($line)
            $used += $line.Length + 1
        }
        elseif ($isSession) { [void]$rest.Add($line) }
    }
    $parts = @()
    $parts += $full
    $parts += ($rest | Select-Object -First 16)
    $lastSession = ($parts | Where-Object { $_ }) -join "`n"
}

# The handoff card is not injected. Last-Session.md covers the same
# ground and is kept current; the cards were going stale.
$handoff = ''

# session-start.sh:49-54 -- the '## Active'..'## Closed' range, then only the
# '### ' headings and '**Status:**' lines, then the first 12 of those.
$threads = ''
$threadsPath = Join-Path $script:BeyinMemoryDir 'Threads.md'
$lines = @()
if ($resume) { $lines = Get-BeyinFileLines -Path $threadsPath }
if ($lines.Count) {
    $inRange = $false
    $picked = [System.Collections.Generic.List[string]]::new()
    foreach ($line in $lines) {
        if (-not $inRange -and $line -match '^## Active') { $inRange = $true }
        if ($inRange) {
            if ($line -match '^### ' -or $line -match '^\*\*Status:\*\*') { $picked.Add($line) }
            # sed's range is inclusive of the closing address, but the closing
            # line is '## Closed' and never matches the grep above, so stopping
            # here is equivalent.
            if ($line -match '^## Closed') { break }
        }
    }
    $threads = ($picked | Select-Object -First 12) -join "`n"
}

# Shared scope reader; native fallback retains common rules without Python.
$rules = ''
$rulesPath = Join-Path $script:BeyinMemoryDir 'Kurallar.md'
$python = Get-BeyinPython
$ruleReader = Join-Path $script:BeyinProjectDir '.claude/scripts/context_rules.py'
if (-not $manual) {
    if ($python -and (Test-Path -LiteralPath $ruleReader)) {
        try {
            $ruleOutput = @(& $python $ruleReader --vault $script:BeyinProjectDir 2>$null)
            if ($LASTEXITCODE -eq 0) { $rules = $ruleOutput -join "`n" }
        } catch { }
    }
    if (-not $rules) {
        $lines = Get-BeyinFileLines -Path $rulesPath
        $rules = ($lines | Select-Object -First 60) -join "`n"
    }
}

# session-start.sh -- the FIRST '## ' heading (newest first) and 24 lines.
$journal = ''
$journalPath = Join-Path $script:BeyinMemoryDir 'Journal.md'
$lines = @()
if ($resume) { $lines = Get-BeyinFileLines -Path $journalPath }
if ($lines.Count) {
    # Journal en yeniden eskiye dizilir; ilk tarih basligi guncel
    # bolumdur. Onceki surum son basligi aliyordu, yani en eskiyi
    # enjekte ediyordu ve guncel girisler hic gorunmuyordu.
    $firstHeading = -1
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match '^## ') { $firstHeading = $i; break }
    }
    if ($firstHeading -ge 0) {
        $end = [Math]::Min($firstHeading + 24, $lines.Count - 1)
        $journal = ($lines[$firstHeading..$end]) -join "`n"
    }
}

# session-start.sh -- index eski->yeni sirada yazilir. Bastan pencere
# almak en ESKI satirlari baglamda tutar ve her oturumda en yeni
# kavramlari dusurur. Bu yuzden sondan 13 satir alinir.
$index = ''
$indexPath = Join-Path $script:BeyinProjectDir 'knowledge\index.md'
$lines = @()
if ($resume) { $lines = Get-BeyinFileLines -Path $indexPath }
if ($lines.Count) {
    $index = (($lines | Select-Object -Last 6) | Where-Object { $_ }) -join "`n"
}

# session-start.sh:80-91 -- today's daily log, else YESTERDAY's. The fallback is
# not optional: on a day with no session yet, it is the only recent context.
$daily = ''
$dailyFile = ''
$todayPath = Join-Path $script:BeyinProjectDir ("daily\{0}.md" -f (Get-Date -Format 'yyyy-MM-dd'))
if (Test-Path -LiteralPath $todayPath -PathType Leaf) {
    $dailyFile = $todayPath
}
else {
    $yesterdayPath = Join-Path $script:BeyinProjectDir ("daily\{0}.md" -f (Get-BeyinYesterday))
    if (Test-Path -LiteralPath $yesterdayPath -PathType Leaf) { $dailyFile = $yesterdayPath }
}
if ($resume -and $dailyFile) {
    try { $daily = (Get-Content -LiteralPath $dailyFile -Tail 8 -ErrorAction Stop) -join "`n" }
    catch { $daily = '' }
}

# session-start.sh:93-107 -- the bare marker plus every per-session one. Each is
# read, turned into a warning, and DELETED: debt is shown once, then cleared.
$reflectionParts = [System.Collections.Generic.List[string]]::new()
if (-not $manual) {
    $reflectionFiles = [System.Collections.Generic.List[string]]::new()
    $reflectionFiles.Add((Join-Path $script:BeyinStateDir 'needs_reflection'))
    foreach ($f in @(Get-ChildItem -LiteralPath $script:BeyinStateDir -File -Filter 'needs_reflection.*' -ErrorAction SilentlyContinue)) {
        $reflectionFiles.Add($f.FullName)
    }
    foreach ($path in $reflectionFiles) {
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { continue }
        $detail = ''
        try { $detail = "$(Get-Content -LiteralPath $path -TotalCount 1 -ErrorAction Stop)".Trim() } catch { }
        if (-not [string]::IsNullOrEmpty($detail)) {
            $reflectionParts.Add("Önceki oturum hafıza güncellemeden bitti: $detail. Anlamlı bir şey olduysa 🔮 850-Companion dosyalarını güncelle.")
        }
        Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
    }
}
$reflection = $reflectionParts -join "`n"


function Limit-BeyinSection {
    <#
    .SYNOPSIS
        session-start.sh:109-123 -- beyin_cap_section.
    .DESCRIPTION
        Hard per-section cap. Over the limit, the text is cut so that the value
        plus a newline plus the note fits, and the note says it was cut.
        Length is counted in UTF-16 units here versus characters in bash; at
        these limits the difference cannot change the outcome.
    #>
    param(
        [string]$Value,
        [Parameter(Mandatory)][int]$Limit,
        [Parameter(Mandatory)][string]$Note
    )
    if ([string]::IsNullOrEmpty($Value)) { return '' }
    if ($Value.Length -le $Limit) { return $Value }
    $keep = $Limit - $Note.Length - 1
    if ($keep -lt 0) { $keep = 0 }
    return ($Value.Substring(0, [Math]::Min($keep, $Value.Length)) + "`n" + $Note)
}

# session-start.sh:125-136
# Kirpma bayragi once kurulur. Limit-BeyinSection saf bir fonksiyondur
# ve $truncated'uIcunde set edemez; ayrica 16.000 tasma yolu disinda
# bolum kirpmasini hic saymiyordu. Saglik paneli "kesinti: yok"
# derken bolumler sessizce kesiliyordu.
$truncated = $false
if ($lastSession.Length -gt 4000) { $truncated = $true }
if ($threads.Length     -gt 2000) { $truncated = $true }
if ($rules.Length       -gt 5400) { $truncated = $true }
if ($journal.Length     -gt 1800) { $truncated = $true }
if ($reflection.Length  -gt 1000) { $truncated = $true }
if ($index.Length       -gt 1000) { $truncated = $true }

$lastSession = Limit-BeyinSection -Value $lastSession -Limit 4000 -Note '[not: son oturum 4.000 karakterde kırpıldı, beyin-doktor çalıştır]'
$threads     = Limit-BeyinSection -Value $threads     -Limit 2000 -Note '[not: aktif konular 2.000 karakterde kırpıldı, beyin-doktor çalıştır]'
$rules       = Limit-BeyinSection -Value $rules       -Limit 5400 -Note '[not: kurallar 5.400 karakterde kırpıldı, beyin-doktor çalıştır]'
$journal     = Limit-BeyinSection -Value $journal     -Limit 1800 -Note '[not: son Journal 1.800 karakterde kırpıldı, beyin-doktor çalıştır]'
$reflection  = Limit-BeyinSection -Value $reflection  -Limit 1000 -Note '[not: hafıza uyarıları 1.000 karakterde kırpıldı, beyin-doktor çalıştır]'
$index       = Limit-BeyinSection -Value $index       -Limit 1000 -Note '[not: indeks bölümü kırpıldı]'

# session-start.sh:138-142
$closing = @'
[Hafıza: Kaynak rotası] Proje ve görev kuralları: 🔮 850-Companion/Scoped-Rules.md (yalnız ilgili bölüm).
Geçmiş gerektiğinde .claude/scripts/memory_search.py ile ilgili kaynağı bul. Devam için ai_context.py --project <proje> --mode resume; ayrıntı için --deep. Kaynakları CLAUDE.md yönlendirir.
Kod görevinde agent_context.py "görev kelimeleri" --project <proje> kullan; kod ilişkisi gerekirse --symbol <sembol> ekle. Proje/checkout kaydı project_registry.py; belirsiz kökü seç, bayat grafı kanıt olarak kullanma. Bayatsa aynı sorguya --refresh ekleyerek yalnız seçilen kökte tek sınırlı yenileme yap. Görev sonunda kod/karar değiştiyse standart akışı uygula: sınırlı graf yenileme + kaynak bağlı devir kaydı + karar güncellemesi (çelişkiyi bildir, kanıtsız kapatma yok) — Code-Graph-Operations.md "Görev sonu güncelleme akışı".
'@.TrimEnd("`r", "`n")
$truncationNote = '[not: indeks kırpıldı, beyin-doktor çalıştır]'
$capDiagnostic = 'Beyin uyarısı: Oturum başlangıç bağlamı 16.000 karakter sınırına sığmadı. Bölüm limitlerini kontrol etmek için beyin-doktor çalıştır.'

function Build-BeyinContext {
    <# session-start.sh:144-156 -- section order is part of the contract. #>
    if ($manual) { return '' }
    $sb = [System.Text.StringBuilder]::new()
    if ($reflection)  { [void]$sb.Append("$reflection`n`n") }

    if ($lastSession) { [void]$sb.Append("[Hafıza: Son Oturum]`n$lastSession`n`n") }
    if ($threads)     { [void]$sb.Append("[Hafıza: Aktif Konular]`n$threads`n`n") }
    if ($rules)       { [void]$sb.Append("[Hafıza: Kurallar]`n$rules`n`n") }
    if ($journal)     { [void]$sb.Append("[Hafıza: Son Journal]`n$journal`n`n") }
    if ($index)       { [void]$sb.Append("[Bilgi Tabanı: İndeks]`n$index`n`n") }
    if ($daily)       { [void]$sb.Append("[Bugünün Logu]`n$daily`n`n") }
    if ($truncated)   { [void]$sb.Append("$truncationNote`n`n") }
    [void]$sb.Append($closing)
    return $sb.ToString()
}

$budget = 16000
$context = Build-BeyinContext

# session-start.sh:158-206 -- over budget, sections are given up in a fixed
# order: index first, then daily, then journal, then reflection.
# Last-Session, Threads, Kurallar and the closing block are protected and
# never trimmed. The handoff card is no longer injected at all.
if ($context.Length -gt $budget) {
    $truncated = $true
    $context = Build-BeyinContext

    $over = $context.Length - $budget
    if ($over -gt 0 -and $index) {
        if ($over -ge $index.Length) { $index = '' }
        else { $index = $index.Substring(0, $index.Length - $over) }
        $context = Build-BeyinContext
    }

    $over = $context.Length - $budget
    if ($over -gt 0 -and $daily) {
        # Note the asymmetry, and that it is upstream's: the daily log is cut
        # from the FRONT so the most recent lines survive.
        if ($over -ge $daily.Length) { $daily = '' }
        else { $daily = $daily.Substring($over) }
        $context = Build-BeyinContext
    }

    $over = $context.Length - $budget
    if ($over -gt 0 -and $journal) {
        if ($over -ge $journal.Length) { $journal = '' }
        else { $journal = $journal.Substring(0, $journal.Length - $over) }
        $context = Build-BeyinContext
    }

    $over = $context.Length - $budget
    if ($over -gt 0 -and $reflection) {
        if ($over -ge $reflection.Length) { $reflection = '' }
        else { $reflection = $reflection.Substring(0, $reflection.Length - $over) }
        $context = Build-BeyinContext
    }
}

# session-start.sh:208-210 -- still over after giving up everything optional:
# say so instead of injecting a broken context.
if ($context.Length -gt $budget) { $context = $capDiagnostic }

# session-start.sh:212-224 emit-oncesi olcum -- toplam karakter ve kesinti bayragi
# injection-meter.json dosyasina yazilir; publish_health buradan okur.
try {
    $meterTruncated = 0
    if ($truncated) { $meterTruncated = 1 }
    $meterJson = '{{"generated": "{10}", "total": {0}, "truncated": {1}, "sections": {{"reflection": {2}, "handoff": {3}, "last_session": {4}, "threads": {5}, "rules": {6}, "journal": {7}, "index": {8}, "daily": {9}}}}}' -f `
        $context.Length, $meterTruncated, $reflection.Length, $handoff.Length, `
        $lastSession.Length, $threads.Length, $rules.Length, $journal.Length, `
        $index.Length, $daily.Length, [DateTimeOffset]::UtcNow.ToString('o')
    [System.IO.File]::WriteAllText(
        (Join-Path $script:BeyinStateDir 'injection-meter.json'),
        $meterJson, [System.Text.UTF8Encoding]::new($false))
}
catch { }

# session-start.sh:226
if (-not [string]::IsNullOrEmpty($context)) {
    Write-BeyinEmit -Event 'SessionStart' -Text $context
}

# session-start.sh catch-up parity: after context is emitted, ask flush.py to
# compile only completed days. The child is detached so it cannot delay or
# contaminate the hook JSON written above.
try {
    $python = Get-BeyinPython
    $flush = Join-Path $script:BeyinProjectDir '.claude\scripts\flush.py'
    $maintain = Join-Path $script:BeyinProjectDir '.claude\scripts\memory_maintain.py'
    if ($python -and (Test-Path -LiteralPath $flush -PathType Leaf)) {
        Start-BeyinPythonDetached -Python $python `
            -Arguments @($flush, '--maybe-compile') `
            -WorkingDirectory $script:BeyinProjectDir
    }
    if ($python -and (Test-Path -LiteralPath $maintain -PathType Leaf)) {
        Start-BeyinPythonDetached -Python $python `
            -Arguments @($maintain, '--quiet') `
            -WorkingDirectory $script:BeyinProjectDir
    }
}
catch { }

exit 0
