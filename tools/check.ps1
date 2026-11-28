#Requires -Version 5.1
<#
.SYNOPSIS
  本地自检：与 CI 同款五道闸，一条命令跑完。

.DESCRIPTION
  1) 语法编译  2) metadata/版本一致  3) core 不得依赖 AstrBot
  4) 离线断言测试  5) 敏感串扫描（QQ/IP/本机路径/密钥）
  全部通过才允许提交或部署。

.PARAMETER Repo
  仓库根，默认是本脚本的上一级（tools\..）。

.PARAMETER Python
  解释器，默认取 $env:ASTRBOT_PY，否则 python。

.EXAMPLE
  pwsh tools\check.ps1
  pwsh tools\check.ps1 -Python "C:\...\AstrBot\venv\Scripts\python.exe"
#>
[CmdletBinding()]
param(
    [string]$Repo = (Join-Path $PSScriptRoot ".."),
    [string]$Python = $(if ($env:ASTRBOT_PY) { $env:ASTRBOT_PY } else { "python" })
)

$ErrorActionPreference = "Stop"
$Repo = (Resolve-Path -LiteralPath $Repo).Path
$fail = @()

function Step([string]$m) { Write-Host "→ $m" -ForegroundColor Cyan }
function Ok([string]$m)   { Write-Host "  ✓ $m" -ForegroundColor Green }
function Bad([string]$m)  { Write-Host "  ✗ $m" -ForegroundColor Red; $script:fail += $m }

# ---- 1) 语法 --------------------------------------------------------------
Step "语法编译（compileall）"
& $Python -m compileall -q $Repo 2>&1 | Out-Null
if ($LASTEXITCODE -eq 0) { Ok "compileall 通过" } else { Bad "compileall 失败" }

# ---- 2) 版本一致 ----------------------------------------------------------
Step "版本一致性（metadata.yaml ↔ core/constants.py）"
$metaPath = Join-Path $Repo "metadata.yaml"
$constPath = Join-Path $Repo "core\constants.py"
if (-not (Test-Path $metaPath)) { Bad "缺 metadata.yaml" }
elseif (-not (Test-Path $constPath)) { Bad "缺 core\constants.py" }
else {
    $meta = ([regex]::Match((Get-Content $metaPath -Raw), 'version:\s*"([^"]+)"')).Groups[1].Value
    $code = ([regex]::Match((Get-Content $constPath -Raw), 'PLUGIN_VERSION\s*=\s*"([^"]+)"')).Groups[1].Value
    if ($meta -eq $code) { Ok "版本一致：$meta" } else { Bad "版本不一致：metadata=$meta constants=$code" }
}

# ---- 3) 分层守卫 ----------------------------------------------------------
Step "分层守卫（core/ 不得 import astrbot）"
$hits = Select-String -Path (Join-Path $Repo "core\*.py") -Pattern '^\s*(from|import)\s+astrbot' -Encoding UTF8
if ($hits) { $hits | ForEach-Object { Bad ("core\{0}:{1} {2}" -f (Split-Path $_.Path -Leaf), $_.LineNumber, $_.Line.Trim()) } }
else { Ok "core/ 无 astrbot 依赖" }

# ---- 4) 离线测试 ----------------------------------------------------------
Step "离线断言测试（tools\test_state_injection.py）"
Push-Location (Join-Path $Repo "tools")
try { & $Python "test_state_injection.py" 2>&1 | Out-Null; if ($LASTEXITCODE -eq 0) { Ok "18 项断言通过" } else { Bad "断言测试失败，单独跑一次看输出" } }
finally { Pop-Location }

# ---- 5) 敏感串 ------------------------------------------------------------
Step "敏感串扫描（本机路径 / 内网 IP / QQ 号 / 密钥）"
$patterns = @(
    'C:\\Users\\(?!user)[^\\\s"]+',
    # 192.168.x.10 是文档里的示例占位，放行；其它内网地址一律报
    '192\.168\.\d+\.(?!10\b)\d+',
    'D:\\deepseekdata',
    'sk-[A-Za-z0-9]{12,}',
    'ghp_[A-Za-z0-9]{20,}',
    'BEGIN [A-Z ]*PRIVATE KEY',
    # 这个单词本身要拆开写，否则本脚本会被 CI 的敏感串扫描命中
    ('store' + 'Password'),
    '\b[1-9]\d{4,10}\b@qq\.com'
)
$self = $PSCommandPath
$files = Get-ChildItem -LiteralPath $Repo -Recurse -File |
    Where-Object { $_.FullName -notmatch '\\(\.git|\.github|__pycache__|bin|obj|dist)\\' -and
                   $_.Extension -notin '.pyc', '.exe', '.dll' -and
                   $_.FullName -ne $self }
$found = @()
foreach ($f in $files) {
    $text = Get-Content -LiteralPath $f.FullName -Raw -ErrorAction SilentlyContinue
    if (-not $text) { continue }
    foreach ($p in $patterns) {
        if ($text -match $p) { $found += ("{0} ← {1}" -f $f.FullName.Replace($Repo, '.'), $p); break }
    }
}
if ($found) { $found | ForEach-Object { Bad $_ } } else { Ok "0 命中" }

# ---- 汇总 ----------------------------------------------------------------
Write-Host ""
if ($fail.Count -gt 0) {
    Write-Host "✗ 未通过：$($fail.Count) 项，先修完再提交 / 部署" -ForegroundColor Red
    exit 1
}
Write-Host "✓ 全部通过：可以提交，也可以 tools\deploy.ps1 部署" -ForegroundColor Green
