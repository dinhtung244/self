param(
    [string]$Config = "configs/flow/flow-original.json",
    [int]$Runs = 3,
    [int]$Warmup = 1,
    [int]$GpuIndex = 0,
    [string]$Output = ""
)

$ErrorActionPreference = "Stop"
$repoPath = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $repoPath ".venv/Scripts/python.exe"
if (-not (Test-Path $pythonPath)) {
    throw "Missing .venv/Scripts/python.exe. Follow docs/WINDOWS.md first."
}
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
if (-not $Output) {
    $jobName = [System.IO.Path]::GetFileNameWithoutExtension($Config)
    $Output = "outputs/thinkpad/$jobName-benchmark.json"
}
Push-Location $repoPath
try {
    & $pythonPath -m video_composer doctor
    if ($LASTEXITCODE -ne 0) { throw "FFmpeg/libass doctor failed" }
    & $pythonPath -m video_composer validate $Config
    if ($LASTEXITCODE -ne 0) { throw "Config or media preflight failed" }
    & $pythonPath scripts/benchmark.py $Config --runs $Runs --warmup $Warmup --gpu-index $GpuIndex --encoders libx264 h264_nvenc --output $Output
    $resultCode = $LASTEXITCODE
    if ($resultCode -eq 2) {
        Write-Warning "Comparison incomplete (e.g. NVENC unavailable). Inspect JSON/console logs; CPU results are retained."
    } elseif ($resultCode -ne 0) {
        throw "Benchmark failed; inspect outputs/thinkpad"
    }
    Write-Output "Results: $Output"
} finally {
    Pop-Location
}
exit $resultCode
