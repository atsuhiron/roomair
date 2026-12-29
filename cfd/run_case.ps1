# OpenFOAM のメッシュ作成と計算を実行する。
#   powershell -ExecutionPolicy Bypass -File cfd\run_case.ps1 -Step mesh
#   powershell -ExecutionPolicy Bypass -File cfd\run_case.ps1 -Step solve
param(
    [ValidateSet("mesh", "solve")][string]$Step = "mesh",
    [string]$Case = "room1_heating"
)
$root = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) $Case
# MPI などを確実に見つけられるよう、最新の PATH を読み込む
$env:PATH = [Environment]::GetEnvironmentVariable("PATH", "Machine") + ";" + [Environment]::GetEnvironmentVariable("PATH", "User")
$start = Get-Date
if ($Step -eq "mesh") {
    Set-Location "$root\meshCase"
    cmd /c ".\Allmesh.bat > run.log 2>&1"
    # 面が 1 つも入らなかった境界はメッシュから消え、計算が発散する原因になるので、ここで止める
    $solids = Select-String -Path "$root\meshCase\constant\triSurface\*_Geometry.stl" -Pattern '^\s*solid\s+(patch_[1-9]\w*)' | ForEach-Object { $_.Matches[0].Groups[1].Value } | Select-Object -Unique
    $text = [IO.File]::ReadAllText("$root\meshCase\constant\polyMesh\boundary")
    $empty = $solids | Where-Object { $text -notmatch "\b$_\s*\{[^}]*nFaces\s+[1-9]" }
    if ($empty) { "mesh: 面のない境界があります: $empty"; exit 1 }
} else {
    Set-Location "$root\case"
    cmd /c ".\Allrun.bat > run.log 2>&1"
}
$code = $LASTEXITCODE
"{0}: exit {1}, {2:N0} s" -f $Step, $code, ((Get-Date) - $start).TotalSeconds
exit $code
