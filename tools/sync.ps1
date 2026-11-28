#Requires -Version 5.1
<#
.SYNOPSIS
  线上 → 仓库 的单向回写（应急热修后收敛用）。

.DESCRIPTION
  正常流程是 repo 改 → deploy 部署，线上不需要手改。
  只有在线上临时改过、验证通过之后，才用本脚本把线上内容抄回 repo，
  保证两边重新一致（差异为 0）。抄完必须 git diff 审读再提交。

  默认只打印差异，不动文件；确认后用 -Apply 落地。

.PARAMETER Repo
  仓库根，默认 tools\..。

.PARAMETER PluginsDir
  AstrBot 的 data\plugins；默认环境变量 ASTRBOT_PLUGINS_DIR，或 AstrBot 默认安装位置。

.PARAMETER Apply
  真的复制（不传就是只预览）。

.EXAMPLE
  pwsh tools\sync.ps1              # 只看差异
  pwsh tools\sync.ps1 -Apply       # 线上内容覆盖 repo
#>
[CmdletBinding()]
param(
    [string]$Repo = (Join-Path $PSScriptRoot ".."),
    [string]$PluginsDir = $(
        if ($env:ASTRBOT_PLUGINS_DIR) { $env:ASTRBOT_PLUGINS_DIR }
        else {
            $guess = Join-Path $env:USERPROFILE "OneDrive\Desktop\AstrBot\data\plugins"
            if (Test-Path -LiteralPath $guess) { $guess } else { "" }
        }
    ),
    [string]$PluginDirName = "astrbot_plugin_status_monitor",
    [switch]$Apply
)

$ErrorActionPreference = "Stop"
$Repo = (Resolve-Path -LiteralPath $Repo).Path
if (-not $PluginsDir) { Write-Host "✗ 找不到 data\plugins，用 -PluginsDir 指定" -ForegroundColor Red; exit 1 }
$live = Join-Path $PluginsDir $PluginDirName

# 运行时文件（仓库里同名的东西都参与比对；仓库独有的文件不删）
$items = @("main.py", "__init__.py", "_conf_schema.json", "metadata.yaml",
           "README.md", "CHANGELOG.md", "SECURITY.md", "LICENSE",
           "core", "pages", "docs")

$diff = @()
foreach ($i in $items) {
    $lp = Join-Path $live $i
    $rp = Join-Path $Repo $i
    if (-not (Test-Path -LiteralPath $lp)) { continue }
    if (Test-Path -LiteralPath $lp -PathType Container) {
        foreach ($f in Get-ChildItem -LiteralPath $lp -Recurse -File) {
            if ($f.FullName -match '__pycache__') { continue }
            $rel = $f.FullName.Substring($live.Length).TrimStart('\')
            $target = Join-Path $Repo $rel
            $h1 = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash
            $h2 = if (Test-Path -LiteralPath $target) { (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash } else { "" }
            if ($h1 -ne $h2) { $diff += $rel }
        }
    } else {
        $target = Join-Path $Repo $i
        $h1 = (Get-FileHash -LiteralPath $lp -Algorithm SHA256).Hash
        $h2 = if (Test-Path -LiteralPath $target) { (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash } else { "" }
        if ($h1 -ne $h2) { $diff += $i }
    }
}

if (-not $diff) {
    Write-Host "✓ 线上与仓库一致（0 个文件不同）" -ForegroundColor Green
    exit 0
}

Write-Host "线上与仓库不一致，共 $($diff.Count) 个文件：" -ForegroundColor Yellow
$diff | ForEach-Object { Write-Host "  · $_" }

if (-not $Apply) {
    Write-Host ""
    Write-Host "以上仅为预览。确认线上版本可用后，用 -Apply 抄回仓库，再 git diff 审读提交。" -ForegroundColor DarkGray
    exit 2
}

foreach ($rel in $diff) {
    $src = Join-Path $live $rel
    $dst = Join-Path $Repo $rel
    $dstDir = Split-Path -Parent $dst
    if (-not (Test-Path -LiteralPath $dstDir)) { New-Item -ItemType Directory -Path $dstDir -Force | Out-Null }
    Copy-Item -LiteralPath $src -Destination $dst -Force
    Write-Host "  ✓ $rel"
}
Write-Host ""
Write-Host "已抄回。下一步：git diff 审读 → tools\check.ps1 → commit → publish" -ForegroundColor Cyan
