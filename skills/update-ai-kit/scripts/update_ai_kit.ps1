﻿#Requires -Version 5.1
<#
.SYNOPSIS
    Native Windows PowerShell sync, conflict detection, and Task Scheduler manager for ai-kit.
.DESCRIPTION
    Works on Windows without requiring Python. Shares the exact same cache directory,
    state.json format, conflict checks, and Scheduled Task name as update_ai_kit.py.
#>

[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet("preflight", "sync", "status", "enable-auto", "disable-auto")]
    [string]$Command = "sync",

    [string]$Repo = "",
    [string]$Branch = "",
    [string]$CacheDir = "",
    [string]$TargetDir = "",
    [string]$CursorDir = "",
    [int]$IntervalMinutes = 30,
    [switch]$SkipFetch,
    [switch]$SkipInitialSync,
    [switch]$Quiet,
    [switch]$AllowRemote
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$DefaultRepoUrl = "git@git.texcloud.co:TexCloud/ai-kit.git"
$DefaultBranch = "main"
$TaskName = "TexCloud-ai-kit-auto-update"
$MaxLogBytes = 256 * 1024
$LockStaleSeconds = 300

$ExcludedNames = @(".git", ".DS_Store", "Thumbs.db", "__pycache__")
$ExcludedRelPaths = @(".cursor-plugin/marketplace.json")

function Get-UtcIsoNow {
    return (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
}

function Resolve-Paths {
    $homeDir = $env:USERPROFILE
    if (-not $homeDir) { $homeDir = $HOME }

    $cDir = $CursorDir
    if (-not $cDir) { $cDir = $env:AI_KIT_CURSOR_DIR }
    if (-not $cDir) { $cDir = Join-Path $homeDir ".cursor" }

    $caDir = $CacheDir
    if (-not $caDir) { $caDir = $env:AI_KIT_CACHE_DIR }
    if (-not $caDir) { $caDir = Join-Path (Join-Path $homeDir ".cache") "ai-kit" }

    $tDir = $TargetDir
    if (-not $tDir) { $tDir = $env:AI_KIT_TARGET_DIR }
    if (-not $tDir) { $tDir = Join-Path (Join-Path (Join-Path $cDir "plugins") "local") "ai-kit" }

    return @{
        CursorDir = $cDir
        CacheDir  = $caDir
        TargetDir = $tDir
    }
}

function Load-JsonDict {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        return @{}
    }
    try {
        $raw = Get-Content -LiteralPath $Path -Raw -Encoding UTF8
        if (-not $raw.Trim()) { return @{} }
        $obj = $raw | ConvertFrom-Json
        $map = @{}
        if ($obj -is [System.Management.Automation.PSCustomObject]) {
            foreach ($prop in $obj.PSObject.Properties) {
                $map[$prop.Name] = $prop.Value
            }
        }
        return $map
    } catch {
        return @{}
    }
}

function Save-JsonDict {
    param([string]$Path, [hashtable]$Data)
    $parent = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }
    $json = ($Data | ConvertTo-Json -Depth 8) + "`n"
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $json, $utf8NoBom)
}

function Append-AutoLog {
    param([string]$LogPath, [string]$Message)
    $parent = Split-Path -Parent $LogPath
    if (-not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }
    if (Test-Path -LiteralPath $LogPath -PathType Leaf) {
        $info = Get-Item -LiteralPath $LogPath
        if ($info.Length -gt $MaxLogBytes) {
            $lines = @(Get-Content -LiteralPath $LogPath -Tail 200 -ErrorAction SilentlyContinue)
            $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
            [System.IO.File]::WriteAllLines($LogPath, $lines, $utf8NoBom)
        }
    }
    $entry = "[{0}] {1}" -f (Get-UtcIsoNow), $Message
    Add-Content -LiteralPath $LogPath -Value $entry -Encoding UTF8
}

function Invoke-Git {
    param(
        [string[]]$GitArgs,
        [switch]$AllowFailure
    )
    $prevPrompt = $env:GIT_TERMINAL_PROMPT
    $env:GIT_TERMINAL_PROMPT = "0"
    try {
        $output = & git @GitArgs 2>&1
        $code = $LASTEXITCODE
        $text = ($output | ForEach-Object { $_.ToString() }) -join "`n"
        if (-not $AllowFailure -and $code -ne 0) {
            throw "git $($GitArgs -join ' ') 失败（退出码 $code）：$text"
        }
        return @{ ExitCode = $code; Output = $text.Trim() }
    } finally {
        $env:GIT_TERMINAL_PROMPT = $prevPrompt
    }
}

function Test-ExcludedPath {
    param([string]$RelPosix)
    if ($ExcludedRelPaths -contains $RelPosix) { return $true }
    $parts = $RelPosix.Split("/")
    foreach ($p in $parts) {
        if ($ExcludedNames -contains $p) { return $true }
    }
    $leaf = $parts[$parts.Length - 1]
    if ($leaf.EndsWith(".pyc") -or $leaf.EndsWith(".pyo")) { return $true }
    return $false
}

function Get-RelativePosix {
    param([string]$RootPath, [string]$FullPath)
    $rootNorm = (Resolve-Path -LiteralPath $RootPath).Path.TrimEnd("\", "/")
    $fullNorm = (Resolve-Path -LiteralPath $FullPath).Path
    $rel = $fullNorm.Substring($rootNorm.Length).TrimStart("\", "/")
    return $rel.Replace("\", "/")
}

function Get-PluginSnapshot {
    param([string]$RootPath)
    $snap = @{}
    if (-not (Test-Path -LiteralPath $RootPath -PathType Container)) {
        return $snap
    }
    $files = Get-ChildItem -LiteralPath $RootPath -Recurse -File -Force -ErrorAction SilentlyContinue
    foreach ($f in $files) {
        $rel = Get-RelativePosix -RootPath $RootPath -FullPath $f.FullName
        if (Test-ExcludedPath -RelPosix $rel) { continue }
        $hash = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        $snap[$rel] = $hash
    }
    return $snap
}

function Get-StringSha256 {
    param([string]$Text)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($Text)
        $hashBytes = $sha.ComputeHash($bytes)
        return ([System.BitConverter]::ToString($hashBytes)).Replace("-", "").ToLowerInvariant()
    } finally {
        $sha.Dispose()
    }
}

function Split-Components {
    param([hashtable]$Snapshot)
    $skillBuckets = @{}
    $rules = @{}
    $others = @{}

    foreach ($rel in ($Snapshot.Keys | Sort-Object)) {
        $parts = $rel.Split("/")
        if ($parts.Length -ge 3 -and $parts[0] -eq "skills") {
            $skillName = $parts[1]
            if (-not $skillBuckets.ContainsKey($skillName)) {
                $skillBuckets[$skillName] = New-Object System.Collections.ArrayList
            }
            [void]$skillBuckets[$skillName].Add("${rel}:$($Snapshot[$rel])")
        } elseif ($parts.Length -ge 2 -and $parts[0] -eq "rules") {
            $ruleName = ($parts[1..($parts.Length - 1)] -join "/")
            $rules[$ruleName] = $Snapshot[$rel]
        } else {
            $others[$rel] = $Snapshot[$rel]
        }
    }

    $skills = @{}
    foreach ($name in ($skillBuckets.Keys | Sort-Object)) {
        $joined = ($skillBuckets[$name] | Sort-Object) -join "`n"
        $skills[$name] = Get-StringSha256 -Text $joined
    }

    return @{
        Skills = $skills
        Rules  = $rules
        Others = $others
    }
}

function Compare-ComponentMaps {
    param([hashtable]$Before, [hashtable]$After)
    $added = @($After.Keys | Where-Object { -not $Before.ContainsKey($_) } | Sort-Object)
    $removed = @($Before.Keys | Where-Object { -not $After.ContainsKey($_) } | Sort-Object)
    $modified = @($After.Keys | Where-Object { $Before.ContainsKey($_) -and $Before[$_] -ne $After[$_] } | Sort-Object)
    return @{
        Added    = $added
        Modified = $modified
        Removed  = $removed
    }
}

function Format-DiffLine {
    param([hashtable]$Diff)
    $parts = @()
    if ($Diff.Added.Count -gt 0)    { $parts += ("新增：" + ($Diff.Added -join "、")) }
    if ($Diff.Modified.Count -gt 0) { $parts += ("更新：" + ($Diff.Modified -join "、")) }
    if ($Diff.Removed.Count -gt 0)  { $parts += ("移除：" + ($Diff.Removed -join "、")) }
    if ($parts.Count -eq 0) { return "无变更" }
    return ($parts -join "；")
}

function Resolve-PluginSource {
    param([string]$RepoDir)
    $candidates = @(
        @{ Path = $RepoDir; Layout = "root" },
        @{ Path = (Join-Path (Join-Path $RepoDir "plugins") "ai-kit"); Layout = "plugins/ai-kit" }
    )
    foreach ($cand in $candidates) {
        $manifestPath = Join-Path (Join-Path $cand.Path ".cursor-plugin") "plugin.json"
        if (Test-Path -LiteralPath $manifestPath -PathType Leaf) {
            $manifest = Load-JsonDict -Path $manifestPath
            if ($manifest.ContainsKey("name") -and $manifest["name"]) {
                return @{ Path = $cand.Path; Layout = $cand.Layout; Manifest = $manifest }
            }
            throw "插件清单格式无效（缺少 name 字段）：$manifestPath"
        }
    }
    throw "未在仓库中找到有效的 .cursor-plugin/plugin.json（已检查根目录与 plugins/ai-kit/）：$RepoDir"
}

function Sync-DirectoryMirror {
    param([string]$SrcRoot, [string]$DstRoot)
    if (-not (Test-Path -LiteralPath $DstRoot)) {
        New-Item -ItemType Directory -Force -Path $DstRoot | Out-Null
    }

    $desiredFiles = @{}
    $srcFiles = Get-ChildItem -LiteralPath $SrcRoot -Recurse -File -Force -ErrorAction SilentlyContinue
    foreach ($f in $srcFiles) {
        $rel = Get-RelativePosix -RootPath $SrcRoot -FullPath $f.FullName
        if (Test-ExcludedPath -RelPosix $rel) { continue }
        $desiredFiles[$rel] = $f.FullName
    }

    foreach ($rel in ($desiredFiles.Keys | Sort-Object)) {
        $srcFile = $desiredFiles[$rel]
        $dstFile = Join-Path $DstRoot ($rel.Replace("/", "\"))
        $dstParent = Split-Path -Parent $dstFile
        if (-not (Test-Path -LiteralPath $dstParent)) {
            New-Item -ItemType Directory -Force -Path $dstParent | Out-Null
        }
        $needCopy = $true
        if (Test-Path -LiteralPath $dstFile -PathType Leaf) {
            $h1 = (Get-FileHash -LiteralPath $srcFile -Algorithm SHA256).Hash
            $h2 = (Get-FileHash -LiteralPath $dstFile -Algorithm SHA256).Hash
            if ($h1 -eq $h2) { $needCopy = $false }
        }
        if ($needCopy) {
            Copy-Item -LiteralPath $srcFile -Destination $dstFile -Force
        }
    }

    $dstFiles = Get-ChildItem -LiteralPath $DstRoot -Recurse -File -Force -ErrorAction SilentlyContinue
    foreach ($f in $dstFiles) {
        $rel = Get-RelativePosix -RootPath $DstRoot -FullPath $f.FullName
        if (-not $desiredFiles.ContainsKey($rel)) {
            Remove-Item -LiteralPath $f.FullName -Force -ErrorAction SilentlyContinue
        }
    }

    $dstDirs = @(Get-ChildItem -LiteralPath $DstRoot -Recurse -Directory -Force -ErrorAction SilentlyContinue | Sort-Object { $_.FullName.Length } -Descending)
    foreach ($d in $dstDirs) {
        $children = @(Get-ChildItem -LiteralPath $d.FullName -Force -ErrorAction SilentlyContinue)
        if ($children.Count -eq 0) {
            Remove-Item -LiteralPath $d.FullName -Force -ErrorAction SilentlyContinue
        }
    }
}

function Find-Conflicts {
    param([string]$CursorBaseDir, [string[]]$SkillNames)
    $caches = New-Object System.Collections.ArrayList
    $seen = @{}
    $cacheRoot = Join-Path (Join-Path $CursorBaseDir "plugins") "cache"
    if (Test-Path -LiteralPath $cacheRoot -PathType Container) {
        $direct = Join-Path $cacheRoot "ai-kit"
        if ((Test-Path -LiteralPath $direct -PathType Container) -and (@(Get-ChildItem -LiteralPath $direct -Force -ErrorAction SilentlyContinue).Count -gt 0)) {
            $seen[$direct] = $true
            [void]$caches.Add($direct)
        }
        foreach ($child in (Get-ChildItem -LiteralPath $cacheRoot -Directory -Force -ErrorAction SilentlyContinue)) {
            $nested = Join-Path $child.FullName "ai-kit"
            if (Test-Path -LiteralPath $nested -PathType Container) {
                if (-not $seen.ContainsKey($child.FullName) -and -not $seen.ContainsKey($nested)) {
                    $seen[$nested] = $true
                    [void]$caches.Add($nested)
                }
            }
        }
    }

    $dups = New-Object System.Collections.ArrayList
    $personalSkills = Join-Path $CursorBaseDir "skills"
    if (Test-Path -LiteralPath $personalSkills -PathType Container) {
        foreach ($s in ($SkillNames | Sort-Object -Unique)) {
            $cand = Join-Path $personalSkills $s
            if (Test-Path -LiteralPath $cand) {
                [void]$dups.Add($cand)
            }
        }
    }

    return @{
        MarketplaceCaches       = @($caches)
        DuplicatePersonalSkills = @($dups)
    }
}

function Get-AutoTaskStatus {
    $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($t) {
        return @{ Enabled = $true; State = $t.State.ToString(); TaskName = $TaskName }
    }
    return @{ Enabled = $false; State = "Disabled"; TaskName = $TaskName }
}

function Acquire-SyncLock {
    param([string]$LockPath)
    $parent = Split-Path -Parent $LockPath
    if (-not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }
    if (Test-Path -LiteralPath $LockPath -PathType Leaf) {
        $age = ((Get-Date) - (Get-Item -LiteralPath $LockPath).LastWriteTime).TotalSeconds
        if ($age -gt $LockStaleSeconds) {
            Remove-Item -LiteralPath $LockPath -Force -ErrorAction SilentlyContinue
        } else {
            throw "检测到另一个 ai-kit 更新任务正在运行（锁文件：$LockPath），请稍后重试。"
        }
    }
    Set-Content -LiteralPath $LockPath -Value ("{`"pid`":$PID,`"time`":`"$(Get-UtcIsoNow)`"}") -Encoding UTF8
}

function Invoke-AiKitSync {
    param([hashtable]$Paths)
    $cacheDir = $Paths.CacheDir
    $targetDir = $Paths.TargetDir
    $cursorDir = $Paths.CursorDir
    $repoDir = Join-Path $cacheDir "repo"
    $statePath = Join-Path $cacheDir "state.json"
    $lockPath = Join-Path $cacheDir "sync.lock"
    $logPath = Join-Path $cacheDir "auto-update.log"

    Acquire-SyncLock -LockPath $lockPath
    try {
        $prevState = Load-JsonDict -Path $statePath
        $targetManifestPath = Join-Path (Join-Path $targetDir ".cursor-plugin") "plugin.json"
        $targetExisted = Test-Path -LiteralPath $targetManifestPath -PathType Leaf

        $beforeSnap = Get-PluginSnapshot -RootPath $targetDir
        $beforeComp = Split-Components -Snapshot $beforeSnap
        $beforeManifest = if ($targetExisted) { Load-JsonDict -Path $targetManifestPath } else { @{} }
        $beforeVersion = if ($beforeManifest.ContainsKey("version")) { [string]$beforeManifest["version"] } else { "" }
        $beforeCommit = if ($targetExisted -and $prevState.ContainsKey("installed_commit")) { [string]$prevState["installed_commit"] } else { "" }

        $effRepo = $Repo
        if (-not $effRepo) { $effRepo = $env:AI_KIT_REPO_URL }
        if (-not $effRepo -and $prevState.ContainsKey("repo_url")) { $effRepo = [string]$prevState["repo_url"] }
        if (-not $effRepo) { $effRepo = $DefaultRepoUrl }

        $effBranch = $Branch
        if (-not $effBranch) { $effBranch = $env:AI_KIT_BRANCH }
        if (-not $effBranch -and $prevState.ContainsKey("branch")) { $effBranch = [string]$prevState["branch"] }
        if (-not $effBranch) { $effBranch = $DefaultBranch }

        if (-not $SkipFetch) {
            if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
                throw "未找到 git 命令，请先安装 Git for Windows 并确保在 PATH 中。"
            }
            $gitDir = Join-Path $repoDir ".git"
            if (-not (Test-Path -LiteralPath $gitDir)) {
                if (Test-Path -LiteralPath $repoDir) {
                    Remove-Item -LiteralPath $repoDir -Recurse -Force
                }
                New-Item -ItemType Directory -Force -Path $cacheDir | Out-Null
                Invoke-Git -GitArgs @("clone", "--", $effRepo, $repoDir) | Out-Null
            } else {
                $curUrl = (Invoke-Git -GitArgs @("-C", $repoDir, "remote", "get-url", "origin") -AllowFailure).Output
                if ($Repo -and $curUrl -ne $Repo) {
                    Invoke-Git -GitArgs @("-C", $repoDir, "remote", "set-url", "origin", $Repo) | Out-Null
                } elseif ($curUrl) {
                    $effRepo = $curUrl
                }
            }

            Invoke-Git -GitArgs @("-C", $repoDir, "fetch", "--prune", "origin") | Out-Null
            $verify = Invoke-Git -GitArgs @("-C", $repoDir, "rev-parse", "--verify", "refs/remotes/origin/$effBranch") -AllowFailure
            if ($verify.ExitCode -ne 0 -and -not $Branch) {
                $sym = Invoke-Git -GitArgs @("-C", $repoDir, "symbolic-ref", "--short", "refs/remotes/origin/HEAD") -AllowFailure
                if ($sym.ExitCode -eq 0 -and $sym.Output.StartsWith("origin/")) {
                    $effBranch = $sym.Output.Substring(7)
                }
            }
            Invoke-Git -GitArgs @("-C", $repoDir, "checkout", "-B", $effBranch, "origin/$effBranch") | Out-Null
            Invoke-Git -GitArgs @("-C", $repoDir, "reset", "--hard", "origin/$effBranch") | Out-Null
            Invoke-Git -GitArgs @("-C", $repoDir, "clean", "-fd") -AllowFailure | Out-Null
        } else {
            if (-not (Test-Path -LiteralPath (Join-Path $repoDir ".git"))) {
                throw "指定了 -SkipFetch，但缓存仓库不存在：$repoDir"
            }
            $curUrl = (Invoke-Git -GitArgs @("-C", $repoDir, "remote", "get-url", "origin") -AllowFailure).Output
            if ($curUrl) { $effRepo = $curUrl }
        }

        $afterCommit = (Invoke-Git -GitArgs @("-C", $repoDir, "rev-parse", "HEAD")).Output
        $afterShort = $afterCommit.Substring(0, [Math]::Min(7, $afterCommit.Length))

        $resolved = Resolve-PluginSource -RepoDir $repoDir
        $pluginSrc = $resolved.Path
        $layout = $resolved.Layout
        $afterVersion = if ($resolved.Manifest.ContainsKey("version")) { [string]$resolved.Manifest["version"] } else { "unknown" }

        $afterSnap = Get-PluginSnapshot -RootPath $pluginSrc
        $afterComp = Split-Components -Snapshot $afterSnap

        Sync-DirectoryMirror -SrcRoot $pluginSrc -DstRoot $targetDir

        $skillDiff = Compare-ComponentMaps -Before $beforeComp.Skills -After $afterComp.Skills
        $ruleDiff = Compare-ComponentMaps -Before $beforeComp.Rules -After $afterComp.Rules
        $otherDiff = Compare-ComponentMaps -Before $beforeComp.Others -After $afterComp.Others

        $filesChanged = (-not $targetExisted) -or
            ($skillDiff.Added.Count + $skillDiff.Modified.Count + $skillDiff.Removed.Count +
             $ruleDiff.Added.Count + $ruleDiff.Modified.Count + $ruleDiff.Removed.Count +
             $otherDiff.Added.Count + $otherDiff.Modified.Count + $otherDiff.Removed.Count) -gt 0

        $updated = $filesChanged -or ($beforeCommit -and $beforeCommit -ne $afterCommit)

        $commitLines = @()
        $forcePushed = $false
        if ($beforeCommit -and $beforeCommit -ne $afterCommit) {
            $anc = Invoke-Git -GitArgs @("-C", $repoDir, "merge-base", "--is-ancestor", $beforeCommit, $afterCommit) -AllowFailure
            if ($anc.ExitCode -ne 0) {
                $forcePushed = $true
                $logRes = Invoke-Git -GitArgs @("-C", $repoDir, "log", "-n", "5", "--oneline", $afterCommit) -AllowFailure
                if ($logRes.Output) { $commitLines = @($logRes.Output -split "`n") }
            } else {
                $logRes = Invoke-Git -GitArgs @("-C", $repoDir, "log", "-n", "10", "--oneline", "${beforeCommit}..${afterCommit}") -AllowFailure
                if ($logRes.Output) { $commitLines = @($logRes.Output -split "`n") }
            }
        }

        $currentSkills = @($afterComp.Skills.Keys | Sort-Object)
        $currentRules = @($afterComp.Rules.Keys | Sort-Object)
        $conflicts = Find-Conflicts -CursorBaseDir $cursorDir -SkillNames $currentSkills
        $autoStatus = Get-AutoTaskStatus
        $syncedAt = Get-UtcIsoNow

        Save-JsonDict -Path $statePath -Data @{
            repo_url               = $effRepo
            branch                 = $effBranch
            layout                 = $layout
            installed_commit       = $afterCommit
            installed_short_commit = $afterShort
            installed_version      = $afterVersion
            last_sync_at           = $syncedAt
            target_dir             = $targetDir
            skills                 = $currentSkills
            rules                  = $currentRules
        }

        if ($Quiet) {
            $tag = if ($updated) { "UPDATED" } else { "UP_TO_DATE" }
            $bVer = if ($beforeVersion) { $beforeVersion } else { "none" }
            $bSha = if ($beforeCommit) { $beforeCommit.Substring(0, [Math]::Min(7, $beforeCommit.Length)) } else { "none" }
            Append-AutoLog -LogPath $logPath -Message "$tag version=$bVer->$afterVersion commit=$bSha->$afterShort layout=$layout"
            return
        }

        if (-not $targetExisted) {
            Write-Output "=== ai-kit 首次安装完成 ==="
        } elseif ($updated) {
            Write-Output "=== ai-kit 更新完成 ==="
        } else {
            Write-Output "=== ai-kit 已是最新版本 ==="
        }

        $bVerDisplay = if ($beforeVersion) { $beforeVersion } else { "首次安装" }
        $verLine = if ($bVerDisplay -ne $afterVersion) { "$bVerDisplay -> $afterVersion" } else { "$afterVersion（版本号未变）" }
        $bShaDisplay = if ($beforeCommit) { $beforeCommit.Substring(0, [Math]::Min(7, $beforeCommit.Length)) } elseif (-not $targetExisted) { "首次安装" } else { "未知（首次托管同步）" }
        $shaLine = if ($beforeCommit -and $beforeCommit -eq $afterCommit) {
            "$afterShort（无新提交）"
        } else {
            $txt = "$bShaDisplay -> $afterShort"
            if ($forcePushed) { $txt += "（检测到上游历史改写/强推，已自动强制对齐）" }
            $txt
        }
        $layoutLabel = if ($layout -eq "root") { "根目录结构" } else { "plugins/ai-kit/ 子目录结构" }

        Write-Output "版本：$verLine"
        Write-Output "提交：$shaLine"
        Write-Output "仓库：$effRepo（分支：$effBranch，$layoutLabel）"
        Write-Output "同步目录：$targetDir"
        if ($commitLines.Count -gt 0) {
            Write-Output "近期提交："
            foreach ($line in ($commitLines | Select-Object -First 8)) {
                Write-Output "  - $line"
            }
        }
        Write-Output ("技能（skills/）变化：" + (Format-DiffLine -Diff $skillDiff))
        Write-Output ("规则（rules/）变化：" + (Format-DiffLine -Diff $ruleDiff))
        $otherLine = Format-DiffLine -Diff $otherDiff
        if ($otherLine -ne "无变更") {
            Write-Output "其他文件变化：$otherLine"
        }
        Write-Output ("当前已安装技能（{0}）：{1}" -f $currentSkills.Count, ($(if ($currentSkills.Count -gt 0) { $currentSkills -join "、" } else { "无" })))
        Write-Output ("当前已安装规则（{0}）：{1}" -f $currentRules.Count, ($(if ($currentRules.Count -gt 0) { $currentRules -join "、" } else { "无" })))

        if ($conflicts.MarketplaceCaches.Count -gt 0) {
            Write-Output ""
            Write-Output "[冲突提醒] 检测到旧版 Marketplace 缓存的 ai-kit："
            foreach ($p in $conflicts.MarketplaceCaches) { Write-Output "  - $p" }
            Write-Output "  建议操作：请在 Cursor 的 Plugins / Installed 面板中卸载旧的 Marketplace 版 ai-kit（只需清理一次），避免与本地版重复加载或技能冲突。"
        }
        if ($conflicts.DuplicatePersonalSkills.Count -gt 0) {
            Write-Output ""
            Write-Output "[重复技能提醒] 检测到 ~/.cursor/skills/ 下存在与 ai-kit 同名的个人技能："
            foreach ($p in $conflicts.DuplicatePersonalSkills) { Write-Output "  - $p" }
            Write-Output "  如无本地私有修改，建议移除重复目录，避免覆盖插件内新版技能。"
        }
        if ($conflicts.MarketplaceCaches.Count -eq 0 -and $conflicts.DuplicatePersonalSkills.Count -eq 0) {
            Write-Output "冲突检测：未发现旧版 Marketplace 缓存或重复技能。"
        }

        if ($autoStatus.Enabled) {
            Write-Output "后台自动更新：已开启（Windows 计划任务：$TaskName，状态：$($autoStatus.State)）"
        } else {
            Write-Output "后台自动更新：未开启（发送「/update-ai-kit 开启自动更新」可一键配置后台定时同步）"
        }
    } finally {
        Remove-Item -LiteralPath $lockPath -Force -ErrorAction SilentlyContinue
    }
}

$paths = Resolve-Paths

try {
    switch ($Command) {
        "preflight" {
            $installed = Test-Path -LiteralPath (Join-Path (Join-Path $paths.TargetDir ".cursor-plugin") "plugin.json") -PathType Leaf
            $snap = Get-PluginSnapshot -RootPath $paths.TargetDir
            $comp = Split-Components -Snapshot $snap
            $conflicts = Find-Conflicts -CursorBaseDir $paths.CursorDir -SkillNames @($comp.Skills.Keys)
            Write-Output "环境检查通过（本机平台：Windows，非 Remote-SSH 远程主机）"
            Write-Output ("本地插件目录：{0}（{1}）" -f $paths.TargetDir, ($(if ($installed) { "已安装" } else { "尚未安装" })))
            if ($conflicts.MarketplaceCaches.Count -gt 0) {
                Write-Output ("检测到旧版 Marketplace 缓存：" + ($conflicts.MarketplaceCaches -join "、"))
            } else {
                Write-Output "未检测到旧版 Marketplace 缓存冲突。"
            }
        }
        "sync" {
            Invoke-AiKitSync -Paths $paths
        }
        "status" {
            $manifestPath = Join-Path (Join-Path $paths.TargetDir ".cursor-plugin") "plugin.json"
            $installed = Test-Path -LiteralPath $manifestPath -PathType Leaf
            $manifest = Load-JsonDict -Path $manifestPath
            $state = Load-JsonDict -Path (Join-Path $paths.CacheDir "state.json")
            $snap = Get-PluginSnapshot -RootPath $paths.TargetDir
            $comp = Split-Components -Snapshot $snap
            $skills = @($comp.Skills.Keys | Sort-Object)
            $rules = @($comp.Rules.Keys | Sort-Object)
            $conflicts = Find-Conflicts -CursorBaseDir $paths.CursorDir -SkillNames $skills
            $auto = Get-AutoTaskStatus

            Write-Output "=== ai-kit 状态 ==="
            Write-Output ("安装状态：" + ($(if ($installed) { "已安装" } else { "未安装" })))
            if ($manifest.ContainsKey("version")) {
                $sha = if ($state.ContainsKey("installed_short_commit")) { $state["installed_short_commit"] } else { "未知" }
                Write-Output ("当前版本：{0}（提交：{1}）" -f $manifest["version"], $sha)
            }
            Write-Output ("上次同步：" + ($(if ($state.ContainsKey("last_sync_at")) { $state["last_sync_at"] } else { "未记录" })))
            Write-Output ("同步目录：" + $paths.TargetDir)
            Write-Output ("技能（{0}）：{1}" -f $skills.Count, ($(if ($skills.Count -gt 0) { $skills -join "、" } else { "无" })))
            Write-Output ("规则（{0}）：{1}" -f $rules.Count, ($(if ($rules.Count -gt 0) { $rules -join "、" } else { "无" })))
            if ($conflicts.MarketplaceCaches.Count -gt 0) {
                Write-Output ("[冲突提醒] 旧版 Marketplace 缓存：" + ($conflicts.MarketplaceCaches -join "、"))
            } else {
                Write-Output "冲突检测：无冲突"
            }
            Write-Output ("后台自动更新：" + ($(if ($auto.Enabled) { "已开启（Windows 计划任务：$TaskName）" } else { "未开启" })))
        }
        "enable-auto" {
            if ($IntervalMinutes -lt 5 -or $IntervalMinutes -gt 1440) {
                throw "自动更新间隔必须在 5 到 1440 分钟之间。"
            }
            if (-not $SkipInitialSync) {
                Invoke-AiKitSync -Paths $paths
                Write-Output ""
            }
            $scriptPath = Join-Path (Join-Path (Join-Path (Join-Path $paths.TargetDir "skills") "update-ai-kit") "scripts") "update_ai_kit.ps1"
            if (-not (Test-Path -LiteralPath $scriptPath -PathType Leaf)) {
                throw "未找到同步脚本：$scriptPath"
            }
            $argStr = "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$scriptPath`" sync -Quiet -CacheDir `"$($paths.CacheDir)`" -TargetDir `"$($paths.TargetDir)`" -CursorDir `"$($paths.CursorDir)`""
            $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $argStr
            $triggerLogon = New-ScheduledTaskTrigger -AtLogOn
            $triggerRepeat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes)
            $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -MultipleInstances IgnoreNew
            $currentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
            $principal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Limited

            Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($triggerLogon, $triggerRepeat) -Settings $settings -Principal $principal -Description "Background auto-sync for ai-kit Cursor local plugin" -Force | Out-Null

            Write-Output "已开启后台自动更新（Windows 计划任务：$TaskName）：每 $IntervalMinutes 分钟及开机登录时静默同步。"
            Write-Output ("日志文件：" + (Join-Path $paths.CacheDir "auto-update.log"))
        }
        "disable-auto" {
            $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
            if ($t) {
                Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
                Write-Output "已关闭并移除后台自动更新（Windows 计划任务：$TaskName）。已安装的 ai-kit 插件保持不变。"
            } else {
                Write-Output "后台自动更新本就未开启（Windows 计划任务：$TaskName），无需清理。"
            }
        }
    }
} catch {
    $msg = $_.Exception.Message
    if ($Quiet) {
        Append-AutoLog -LogPath (Join-Path $paths.CacheDir "auto-update.log") -Message "ERROR $msg"
    }
    [Console]::Error.WriteLine("[ERROR] $msg")
    exit 1
}
