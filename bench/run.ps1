# Bench step 1 in one command (Windows PowerShell):
#
#     powershell -ExecutionPolicy Bypass -File bench\run.ps1 [-RunDir D:\somewhere-outside-the-repo]
#
# Downloads the two datasets if they are missing, checks them and the frozen manifest, then stores, indexes and
# measures every size, resuming where an earlier call stopped. It calls no paid model and reads no key. The run
# directory holds a throwaway installation (tens of GiB at 100,000 distractors); delete it when you are done.
param([string]$RunDir = "")
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
if (-not $RunDir) { $RunDir = Join-Path (Split-Path -Parent $repo) "membrain-bench-step1-run" }
$data = Join-Path $RunDir "data"
New-Item -ItemType Directory -Force $data | Out-Null
$sources = @{
    "locomo10.json" = "https://raw.githubusercontent.com/snap-research/locomo/main/data/locomo10.json"
    "longmemeval_s_cleaned.json" = "https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/main/longmemeval_s_cleaned.json"
}
foreach ($name in $sources.Keys) {
    $path = Join-Path $data $name
    if (-not (Test-Path $path)) { curl.exe -sSL --fail -o $path $sources[$name]; if ($LASTEXITCODE) { throw "download failed: $name" } }
}
Set-Location $repo
uv sync --frozen
if ($LASTEXITCODE) { throw "uv sync failed" }
uv run --frozen python bench/build_manifest.py --data $data --check
if ($LASTEXITCODE) { throw "the datasets or the plan differ from bench/manifest.json" }
# The run itself goes beside the datasets, never around them: the runner refuses overlapping directories.
# Each call reports into a new directory: a report never replaces an earlier one.
$results = Join-Path $RunDir ("results-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
uv run --frozen python bench/run_step1.py --data $data --out (Join-Path $RunDir "run") --results $results
if ($LASTEXITCODE) { throw "the run failed" }
