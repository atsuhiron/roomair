# 設定の作成 → メッシュ → 計算 → 画像 を続けて実行する。プロジェクトのフォルダで:
#   .\cfd\run_all.ps1 -Name room1_supply25
#
# 先に model\rooms.py（部屋・家具）と cfd\setup_heating.py（温度・風量など）を編集しておく。
# -Name は結果を入れるフォルダの名前（cfd\<名前>）。省略すると日時になる。
# -Fast を付けると、メッシュを粗く、反復を少なくして速く計算する（値は setup_heating.py の FAST_ で始まる2つ）。
# 同じ名前の結果があるときは止まる。上書きしてよければ -Overwrite を付ける。途中でやめるときは Ctrl+C。
param(
    [string]$Name = "run_" + (Get-Date -Format "yyyyMMdd-HHmmss"),
    [switch]$Fast,
    [switch]$Overwrite
)
$FreeCAD = "$env:LOCALAPPDATA\Programs\FreeCAD 26.3\bin\freecad.exe"
$ParaView = "C:\blueCFD-Core-2024\AddOns\ParaView\bin\pvpython.exe"
$root = Join-Path $PSScriptRoot $Name
$start = Get-Date
$running = $null

function Stop-Here([string]$message) {
    Write-Host "中止: $message" -ForegroundColor Red
    exit 1
}

# 吸込温度の記録を (反復回数, ℃) の並びで返す。計算中のファイルも読めるように開く
function Read-ReturnTemperature {
    $file = "$root\case\postProcessing\returnT\0\surfaceFieldValue.dat"
    if (-not (Test-Path $file)) { return }
    $stream = [IO.File]::Open($file, "Open", "Read", "ReadWrite")
    $reader = New-Object IO.StreamReader $stream
    $text = $reader.ReadToEnd()
    $reader.Close()
    # 書きかけの最後の行を読まないよう、改行で終わっている行だけを使う
    foreach ($m in [regex]::Matches($text, "(?m)^(\d+)\s+([-+\d.e]+)[ \t]*\r?\n")) {
        [pscustomobject]@{ Step = [int]$m.Groups[1].Value; Celsius = [double]$m.Groups[2].Value - 273.15 }
    }
}

function Start-Step([string]$step) {
    $script = Join-Path $PSScriptRoot "run_case.ps1"
    $process = Start-Process powershell -NoNewWindow -PassThru -RedirectStandardOutput "$root\$step.txt" `
        -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$script`" -Step $step -Case $Name"
    $null = $process.Handle   # 先に取っておかないと、終了コードを読めない
    return $process
}

if ($Name -notmatch "^[A-Za-z0-9][A-Za-z0-9_.-]*$") { Stop-Here "-Name は半角の英数字と _ - . だけにしてください: $Name" }
foreach ($program in $FreeCAD, $ParaView) { if (-not (Test-Path $program)) { Stop-Here "見つかりません: $program" } }
$others = Get-CimInstance Win32_Process -Filter "Name='powershell.exe' OR Name='freecad.exe'" |
    Where-Object { $_.CommandLine -match "run_case\.ps1|setup_launcher\.py" }
if ($others) { Stop-Here "ほかの計算が動いています。終わってから実行してください" }
if (Test-Path $root) {
    if (-not (Test-Path "$root\setup_status.txt")) { Stop-Here "cfd\$Name は計算のフォルダではないようなので、使いません" }
    # 設定やメッシュの段階で止まったフォルダは、そのまま使い直せる
    if ((Test-Path "$root\case\postProcessing") -and -not $Overwrite) {
        Stop-Here "cfd\$Name にはもう計算結果があります。別の -Name にするか、消してよければ -Overwrite を付けてください"
    }
    Remove-Item "$root\setup_status.txt"
    if (Test-Path "$root\results") { Remove-Item "$root\results" -Recurse }   # 前の画像と混ざらないようにする
}

try {
    Write-Host "1/4 設定を作成しています（FreeCAD の画面が少しの間開き、自動で閉じます）"
    $env:ROOMAIR_CASE = $Name
    $env:ROOMAIR_FAST = [int][bool]$Fast
    $running = Start-Process $FreeCAD -PassThru -ArgumentList "`"$(Join-Path $PSScriptRoot 'setup_launcher.py')`""
    if (-not $running.WaitForExit(180000)) { Stop-Here "FreeCAD が 3 分たっても終わりません。画面に何か表示されていないか確かめてください" }
    if (-not (Test-Path "$root\setup_status.txt")) { Stop-Here "FreeCAD が途中で終了し、設定を作れませんでした" }
    $status = [IO.File]::ReadAllText("$root\setup_status.txt").Trim()
    if ($status -ne "ok") {
        # 書き間違いなら、その行を示す（部屋の内容の間違いは、理由だけでわかる）
        $where = [regex]::Matches($status, 'File "(?:[^"]*\\)?(\w+)\.py", line (\d+)') | Select-Object -Last 1
        if ($where -and $where.Groups[1].Value -in "rooms", "setup_heating") { Write-Host ("場所: {0}.py の {1} 行目" -f $where.Groups[1].Value, $where.Groups[2].Value) -ForegroundColor Red }
        Stop-Here (($status -split "`r?`n")[-1] + "`n（くわしくは cfd\$Name\setup_status.txt）")
    }

    $conditions = [IO.File]::ReadAllText("$root\conditions.json") | ConvertFrom-Json
    Write-Host ("2/4 メッシュを作っています（幅 {0:N0} mm{1}）" -f $conditions.base_cell_mm, $(if ($Fast) { "、速い設定" }))
    $running = Start-Step "mesh"
    $running.WaitForExit()
    if ($running.ExitCode -ne 0) { Stop-Here ((Get-Content "$root\mesh.txt" -Raw) + "くわしくは cfd\$Name\meshCase\run.log") }

    $last = [int][regex]::Match([IO.File]::ReadAllText("$root\case\system\controlDict"), "(?m)^endTime\s+(\d+);").Groups[1].Value
    Write-Host "3/4 計算しています（全部で $last 回の反復）"
    $running = Start-Step "solve"
    $first = $null
    $shown = 0
    while (-not $running.WaitForExit(3000)) {
        $now = Read-ReturnTemperature | Select-Object -Last 1
        if (-not $now -or $now.Step -eq 0) { continue }
        if (-not $first) { $first = @{ Step = $now.Step; Time = Get-Date } }
        elseif ($now.Step -ge $shown + 100) {
            $shown = $now.Step - $now.Step % 100
            $left = ((Get-Date) - $first.Time).TotalMinutes / ($now.Step - $first.Step) * ($last - $now.Step)
            Write-Host ("    {0,5} / {1}  吸込温度 {2:N2} ℃  残り約 {3:N0} 分" -f $now.Step, $last, $now.Celsius, [math]::Ceiling($left))
        }
    }
    if ($running.ExitCode -ne 0) { Stop-Here "計算が途中で止まりました。くわしくは cfd\$Name\case\log.foamRun" }

    Write-Host "4/4 画像を作っています"
    $running = Start-Process $ParaView -NoNewWindow -PassThru -ArgumentList "`"$(Join-Path $PSScriptRoot 'view_results.py')`" $Name" `
        -RedirectStandardOutput "$root\view.txt" -RedirectStandardError "$root\view_errors.txt"
    $null = $running.Handle
    $running.WaitForExit()
    if ($running.ExitCode -ne 0) { Stop-Here "画像を作れませんでした。くわしくは cfd\$Name\view_errors.txt" }
    Get-Content "$root\view.txt" -Encoding utf8 | Where-Object { $_ -match "^床から" } | ForEach-Object { Write-Host ("    " + $_.Replace([char]0x301C, [char]0xFF5E)) }
} finally {
    # Ctrl+C やエラーで終わるときに、動かしたものを残さない
    if ($running -and -not $running.HasExited) { taskkill /PID $running.Id /T /F 2>&1 | Out-Null }
    Remove-Item env:ROOMAIR_CASE, env:ROOMAIR_FAST -ErrorAction SilentlyContinue
}

$history = @(Read-ReturnTemperature)
# 吸込温度は、落ち着いたあとも ±0.2 ℃ ほど揺れ続ける。最後の 1/4 の平均を結果とし、その前の 1/4 の平均と比べて判断する
$quarter = $history[-1].Step / 4
$end, $earlier = foreach ($back in 0, 1) {
    $to = $history[-1].Step - $back * $quarter
    ($history | Where-Object { $_.Step -gt $to - $quarter -and $_.Step -le $to } | Measure-Object Celsius -Average).Average
}
$gap = $end - $conditions.target_temp_C
# 部屋に入る熱（室内機・熱源）と逃げる熱の差 [W]。同じく最後の 1/4 の平均。落ち着いていれば 0 に近い
$from = $history[-1].Step - $quarter
$flow = Get-Content "$root\case\postProcessing\inflow\0\surfaceFieldValue.dat" | Where-Object { $_ -match "^\d" } |
    ForEach-Object { , [double[]]($_.Trim() -split "\s+") } | Where-Object { $_[0] -gt $from } | ForEach-Object { [math]::Abs($_[1]) } | Measure-Object -Average
$walls = @(Get-Content "$root\case\postProcessing\heatLoss\0\wallHeatFlux.dat" | Where-Object { $_ -match "^\d" } |
    ForEach-Object { $c = $_ -split "\s+"; [pscustomobject]@{ Step = [double]$c[0]; Watt = [double]$c[4] } } | Where-Object { $_.Step -gt $from })
$times = @($walls.Step | Select-Object -Unique).Count
$settled = $false
if ($times) {
    $lost = -($walls | Where-Object { $_.Watt -lt 0 } | Measure-Object Watt -Sum).Sum / $times
    $infrared = ($conditions.heater_infrared_W.PSObject.Properties.Value | Measure-Object -Sum).Sum
    $excess = $flow.Average * 1004.7 * ($conditions.supply_temp_C - $end) + ($walls | Measure-Object Watt -Sum).Sum / $times + $infrared
    # 反復が少なすぎると、変化の途中でもたまたま条件に合うことがあるので、500 回より少ないときは認めない
    $settled = $history[-1].Step -ge 500 -and [math]::Abs($end - $earlier) -le 0.2 -and [math]::Abs($excess) -le 0.1 * $lost
}
Write-Host ""
Write-Host ("完了（{0:N0} 分）: cfd\{1}\results" -f ((Get-Date) - $start).TotalMinutes, $Name) -ForegroundColor Green
Write-Host ("吸込温度 {0:N2} ℃（目標 {1:N1} ℃、吹出温度 {2:N1} ℃）" -f $end, $conditions.target_temp_C, $conditions.supply_temp_C)
if ($times) { Write-Host ("熱の釣り合い: 逃げる熱 {0:N0} W、入る熱との差 {1:+0;-0;0} W" -f $lost, $excess) }
if (-not $settled) {
    $advice = if ($Fast) { "FAST_MAX_ITERATIONS を増やすか、-Fast を外してください" } else { "MAX_ITERATIONS を増やしてください" }
    Write-Host "注意: 温度がまだ落ち着いていません。setup_heating.py の $advice" -ForegroundColor Yellow
} elseif ([math]::Abs($gap) -gt 0.2) {
    Write-Host ("目標と {0:+0.0;-0.0} ℃ ずれています。SUPPLY_TEMP を {1:N1} くらいにして計算し直すと近づきます" -f $gap, ($conditions.supply_temp_C - $gap)) -ForegroundColor Yellow
}