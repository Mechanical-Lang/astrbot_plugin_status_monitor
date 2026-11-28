#Requires -Version 5.1
<#
.SYNOPSIS
  把本仓库（插件根）部署到 AstrBot 的 data\plugins\astrbot_plugin_status_monitor。

.DESCRIPTION
  这个脚本存在的唯一理由：**备份目录名不许带点号**。
  AstrBot 会把 data\plugins 下的每个子目录当成插件，用「data.plugins.<目录名>.main」去 __import__；
  目录名里出现 '.' 就被当成分包分隔符，于是面板「加载失败插件」里永久挂一行
  No module named 'data.plugins.astrbot_plugin_status_monitor.bak_v4'。
  加载器只显式跳过 .plugin-install- / .plugin-upload- / .plugin-backup- 三种前缀
  （astrbot/core/star/star_manager.py:298），所以本脚本的备份一律用 .plugin-backup- 前缀。

.PARAMETER DryRun
  只打印将要做什么，不复制、不改名。
.PARAMETER SkipBackup
  不备份（**不建议**；只有在确认线上目录与归档一致时才用）。
.PARAMETER Reload
  部署完顺手清一次 failed_plugin_dict 里可能的残留记录（调 /api/plugin/uninstall-failed，需要本机面板 JWT）。
  说明：这一步不是必需的——只有在「加载失败插件」里已经挂了旧记录时才需要。

.EXAMPLE
  pwsh .\astrbot-status-monitor\plugin\tools\deploy.ps1 -DryRun
.EXAMPLE
  pwsh .\astrbot-status-monitor\plugin\tools\deploy.ps1
#>
[CmdletBinding()]
param(
    # repo 根就是插件根（2026-11-28 起 repo 是唯一编辑源，不再有 status_monitor_v4 源目录）
    [string]$Source = (Join-Path $PSScriptRoot ".."),
    # 依次尝试：环境变量 → AstrBot 默认安装位置；认不出来就报错，不瞎猜
    [string]$PluginsDir = $(
        if ($env:ASTRBOT_PLUGINS_DIR) { $env:ASTRBOT_PLUGINS_DIR }
        else {
            $guess = Join-Path $env:USERPROFILE "OneDrive\Desktop\AstrBot\data\plugins"
            if (Test-Path -LiteralPath $guess) { $guess } else { "" }
        }
    ),
    [string]$PluginDirName = "astrbot_plugin_status_monitor",
    [switch]$DryRun,
    [switch]$SkipBackup,
    [switch]$Reload
)

$ErrorActionPreference = "Stop"

function Fail([string]$msg) { Write-Host "✗ $msg" -ForegroundColor Red; exit 1 }
function Step([string]$msg) { Write-Host "→ $msg" -ForegroundColor Cyan }
function Ok([string]$msg) { Write-Host "✓ $msg" -ForegroundColor Green }

# ---- 0) 基本检查 ----------------------------------------------------------
$Source = (Resolve-Path -LiteralPath $Source).Path
if (-not $PluginsDir) { Fail "找不到 AstrBot 的 data\plugins：用 -PluginsDir 指定，或设环境变量 ASTRBOT_PLUGINS_DIR" }
$live = Join-Path $PluginsDir $PluginDirName

if (-not (Test-Path -LiteralPath (Join-Path $Source "main.py"))) {
    Fail "源目录里没有 main.py：$Source"
}
if (-not (Test-Path -LiteralPath $live)) {
    Fail "线上插件目录不存在：$live（新装请直接复制，不要用本脚本）"
}

$srcMeta = Get-Content -LiteralPath (Join-Path $Source "metadata.yaml") -Raw
$srcVersion = ([regex]::Match($srcMeta, 'version:\s*"?([^"\r\n]+)"?')).Groups[1].Value.Trim()
Ok "源：$Source（version=$srcVersion）"
Ok "目标：$live"

# ---- 1) 体检：插件目录里有没有会炸的目录名 --------------------------------
Step "检查 $PluginsDir 下是否存在带点号的插件目录（点了名就会 ImportError）"
$dotted = Get-ChildItem -LiteralPath $PluginsDir -Directory -Force |
    Where-Object { $_.Name.Contains(".") -and -not $_.Name.StartsWith(".plugin-backup-") -and
                   -not $_.Name.StartsWith(".plugin-install-") -and -not $_.Name.StartsWith(".plugin-upload-") }
if ($dotted) {
    $dotted | ForEach-Object { Write-Host "  ✗ $($_.Name)  ← 会被当成模块路径，必然 ImportError" -ForegroundColor Yellow }
    Fail "先把上面这些目录改成 .plugin-backup-<名字> 或移出 data\plugins，再部署"
}
Ok "没有会炸的目录名"

# ---- 2) 备份 --------------------------------------------------------------
if ($SkipBackup) {
    Write-Host "! 跳过备份（-SkipBackup）" -ForegroundColor Yellow
} else {
    $stamp = Get-Date -Format "yyyyMMdd_HHmm"
    $backup = Join-Path $PluginsDir ".plugin-backup-$PluginDirName-$stamp"
    if (Test-Path -LiteralPath $backup) { Fail "备份目录已存在：$backup" }
    Step "备份 → $(Split-Path -Leaf $backup)"
    if (-not $DryRun) { Copy-Item -LiteralPath $live -Destination $backup -Recurse -Force }
}

# ---- 3) 覆盖 + 清字节码 ---------------------------------------------------
# 只部署运行需要的文件：tools/docs/.github/config.example 留在仓库，不进线上目录
$items = @("main.py", "__init__.py", "_conf_schema.json", "metadata.yaml",
           "README.md", "CHANGELOG.md", "SECURITY.md", "LICENSE",
           "core", "pages", "docs")
Step "复制 $Source\{$($items -join ', ')} → $live\"
if (-not $DryRun) {
    foreach ($i in $items) {
        $p = Join-Path $Source $i
        if (Test-Path -LiteralPath $p) { Copy-Item -LiteralPath $p -Destination $live -Recurse -Force }
        else { Write-Host "  ? 跳过（不存在）：$i" -ForegroundColor Yellow }
    }
}

$pyc = Get-ChildItem -LiteralPath $live -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue
if ($pyc) {
    Step "清 __pycache__（含子目录）"
    if (-not $DryRun) { $pyc | Remove-Item -Recurse -Force }
}

# ---- 4) 逐文件哈希核对 ----------------------------------------------------
if (-not $DryRun) {
    Step "逐文件哈希核对"
    $files = @("main.py", "__init__.py", "metadata.yaml", "_conf_schema.json", "core\state.py", "core\compose.py")
    $bad = @()
    foreach ($f in $files) {
        $a = (Get-FileHash -LiteralPath (Join-Path $Source $f) -Algorithm SHA256).Hash
        $b = (Get-FileHash -LiteralPath (Join-Path $live  $f) -Algorithm SHA256).Hash
        if ($a -ne $b) { $bad += $f; Write-Host ("  ✗ {0,-20} 不一致" -f $f) -ForegroundColor Red }
        else { Write-Host ("  ✓ {0,-20} {1}" -f $f, $a.Substring(0, 12)) }
    }
    if ($bad) { Fail "以下文件哈希不一致：$($bad -join ', ')" }
}

# ---- 5) 可选的：清面板里的加载失败残留 ------------------------------------
if ($Reload) {
    Step "检查面板「加载失败插件」里有没有本插件的残留记录"
    if ($DryRun) { Write-Host "  (DryRun：不请求)" }
    else {
        $cfgPath = Join-Path (Split-Path -Parent (Split-Path -Parent $PluginsDir)) "cmd_config.json"
        if (-not (Test-Path -LiteralPath $cfgPath)) {
            Write-Host "  ! 找不到 $cfgPath，跳过" -ForegroundColor Yellow
        }
        else {
            $cfg = Get-Content -LiteralPath $cfgPath -Raw | ConvertFrom-Json
            $port = if ($cfg.dashboard.port) { $cfg.dashboard.port } else { 6185 }
            function B64Url([byte[]]$b) { [Convert]::ToBase64String($b).TrimEnd('=').Replace('+', '-').Replace('/', '_') }
            $h = B64Url([Text.Encoding]::UTF8.GetBytes('{"alg":"HS256","typ":"JWT"}'))
            $exp = [DateTimeOffset]::UtcNow.AddMinutes(5).ToUnixTimeSeconds()
            $p = B64Url([Text.Encoding]::UTF8.GetBytes((@{ username = $cfg.dashboard.username; exp = $exp } | ConvertTo-Json -Compress)))
            $hmac = [System.Security.Cryptography.HMACSHA256]::new([Text.Encoding]::UTF8.GetBytes($cfg.dashboard.jwt_secret))
            $jwt = "$h.$p." + (B64Url($hmac.ComputeHash([Text.Encoding]::ASCII.GetBytes("$h.$p"))))
            $auth = @{ Authorization = "Bearer $jwt" }

            try {
                $list = Invoke-RestMethod -Uri "http://127.0.0.1:$port/api/plugin/get" -Headers $auth -TimeoutSec 20
                $msg = [string]$list.message
                # failed_plugin_info 的格式： 加载插件「显示名」(目录: <dir>, 版本: <v>) 时出现问题，原因：xxx
                $names = @([regex]::Matches($msg, '目录:\s*([^,，)]+)') | ForEach-Object { $_.Groups[1].Value.Trim() })
                if (-not $names) { Ok "面板里没有加载失败记录" }
                foreach ($n in $names) {
                    if ($n -notmatch '\.bak') { Write-Host "  ? 跳过 $n（不是 .bak 备份残留，先人工确认再动）" -ForegroundColor Yellow; continue }
                    $still = Join-Path $PluginsDir $n
                    if (Test-Path -LiteralPath $still) {
                        Write-Host "  ! $n 目录还在，先改名成 .plugin-backup-… 再清记录（否则这一步会删掉备份）" -ForegroundColor Yellow
                        continue
                    }
                    $body = @{ dir_name = $n; delete_config = $false; delete_data = $false } | ConvertTo-Json -Compress
                    $r = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$port/api/plugin/uninstall-failed" `
                        -Headers $auth -ContentType "application/json" -Body $body -TimeoutSec 30
                    Write-Host "  ✓ 清掉残留记录 $n（$($r.message)）"
                }
            } catch { Write-Host "  ! 请求失败：$($_.Exception.Message)" -ForegroundColor Yellow }
        }
    }
}

Ok "完成。下一步：WebUI → 插件管理 → 重载 astrbot_plugin_status_monitor（或重启 AstrBot）"
Write-Host "  自查：日志搜 'v$($srcVersion.TrimStart('v')) loaded'；面板「加载失败插件」应为空；聊天发 /statustest" -ForegroundColor DarkGray
