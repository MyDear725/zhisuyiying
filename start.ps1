# 智溯医影 一键启动（Windows PowerShell）
#   powershell -ExecutionPolicy Bypass -File .\start.ps1
#   .\start.ps1 -Archive D:\data\Task04_Hippocampus.tar   使用本地数据包（不下载）
#   .\start.ps1 -BuildFrontend                            从源码重新构建前端（需要 Node.js 18+）
param(
  [string]$Archive = "",
  [switch]$BuildFrontend,
  [switch]$ImagingOnly,
  [string]$HostAddr = "127.0.0.1",
  [int]$Port = 8000,
  [string]$Python = ""
)
$ErrorActionPreference = "Stop"
$env:PYTHONUTF8 = "1"
Set-Location -Path $PSScriptRoot
$Root = (Get-Location).Path

function Test-Py([string[]]$cmd) {
  try {
    $exe = $cmd[0]; $rest = @(); if ($cmd.Length -gt 1) { $rest = $cmd[1..($cmd.Length - 1)] }
    & $exe @rest -c "import sys; sys.exit(0 if (3,11) <= sys.version_info[:2] <= (3,12) else 1)" 2>$null
    return ($LASTEXITCODE -eq 0)
  } catch { return $false }
}

$VenvPy = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
  $candidates = @()
  if ($Python) { $candidates += ,@($Python) }
  $candidates += ,@("py", "-3.12"); $candidates += ,@("py", "-3.11"); $candidates += ,@("python")
  $found = $null
  foreach ($c in $candidates) { if (Test-Py $c) { $found = $c; break } }
  if (-not $found) { Write-Error "需要 Python 3.11 或 3.12（可用 -Python 参数指定 python.exe 路径）"; exit 1 }
  Write-Host "[1/4] 创建虚拟环境 .venv"
  $exe = $found[0]; $rest = @(); if ($found.Length -gt 1) { $rest = $found[1..($found.Length - 1)] }
  & $exe @rest -m venv .venv
  if ($LASTEXITCODE -ne 0) { exit 1 }
}

$Marker = Join-Path $Root ".venv\.deps-installed"
$Lock = Join-Path $Root "backend\requirements.lock.txt"
if (-not (Test-Path $Marker) -or ((Get-Item $Lock).LastWriteTime -gt (Get-Item $Marker).LastWriteTime)) {
  Write-Host "[2/4] 安装后端依赖（锁定版本）"
  & $VenvPy -m pip install --upgrade pip | Out-Null
  & $VenvPy -m pip install -r $Lock
  if ($LASTEXITCODE -ne 0) { exit 1 }
  New-Item -ItemType File -Force -Path $Marker | Out-Null
}

$Dist = Join-Path $Root "frontend\dist\index.html"
if ($BuildFrontend -or -not (Test-Path $Dist)) {
  if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { Write-Error "未找到 npm：请安装 Node.js 18+，或使用压缩包中预构建的 frontend\dist"; exit 1 }
  Write-Host "[3/4] 构建前端"
  Push-Location frontend
  npm.cmd ci; if ($LASTEXITCODE -ne 0) { Pop-Location; exit 1 }
  npm.cmd run build; if ($LASTEXITCODE -ne 0) { Pop-Location; exit 1 }
  Pop-Location
} else {
  Write-Host "[3/4] 使用已构建的前端 frontend\dist（-BuildFrontend 可重新构建）"
}

$Db = Join-Path $Root "data\app.db"
$Report = Join-Path $Root "data\derived\init_report.json"
if ($ImagingOnly) {
  Write-Host "[4/4] Starting the annotation workspace with local image import"
} elseif (-not (Test-Path $Db) -or -not (Test-Path $Report)) {
  Write-Host "[4/4] 初始化数据（下载约 28 MB 并校验、建立题库与检索索引，约 1 分钟）"
  if ($Archive) { & $VenvPy scripts\init_data.py --archive $Archive } else { & $VenvPy scripts\init_data.py }
  if ($LASTEXITCODE -ne 0) { exit 1 }
} else {
  Write-Host "[4/4] 数据已初始化（重新导入：.venv\Scripts\python.exe scripts\init_data.py）"
}

& $VenvPy scripts\start_platform.py --init-only
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "启动服务：http://${HostAddr}:${Port}  （Ctrl+C 停止）"
Set-Location backend
& $VenvPy -m uvicorn app.main:app --host $HostAddr --port $Port
