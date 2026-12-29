[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateScript({
        $_.Trim() -cmatch '^v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*))*)?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$'
    })]
    [string]$Version,

    [string]$Notes = "SlabZero launcher update",

    [switch]$PreRelease
)

$ErrorActionPreference = "Stop"
$Version = $Version.Trim()
$root = Split-Path -Parent $PSScriptRoot
$dist = Join-Path $root "dist"
$stage = Join-Path $dist "stage"
$archive = Join-Path $dist "slabzero-launcher-$Version.zip"
$utf8 = [System.Text.UTF8Encoding]::new($false, $true)
$excludedDirectories = @(".git", ".github", ".vscode", ".venv", "venv", "__pycache__", "dist")

function Copy-ReleaseDirectory {
    param([string]$Source, [string]$Destination)

    foreach ($item in Get-ChildItem -LiteralPath $Source -Force) {
        if ($item.PSIsContainer -and $item.Name -in $excludedDirectories) { continue }
        if (-not $item.PSIsContainer -and
            ($item.Name -like "*.ps1" -or $item.Name -like "*.pyc" -or $item.Name -eq ".DS_Store")) { continue }
        if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
            throw "Cannot package a symbolic link or junction: $($item.FullName)"
        }

        $destinationPath = Join-Path $Destination $item.Name
        if ($item.PSIsContainer) {
            New-Item -ItemType Directory -Path $destinationPath | Out-Null
            Copy-ReleaseDirectory -Source $item.FullName -Destination $destinationPath
        } else {
            Copy-Item -LiteralPath $item.FullName -Destination $destinationPath -Force
            $copy = Get-Item -LiteralPath $destinationPath -Force
            $copy.Attributes = $copy.Attributes -band (-bnot ([System.IO.FileAttributes]::Hidden -bor [System.IO.FileAttributes]::ReadOnly))
        }
    }
}

Push-Location -LiteralPath $root
try {
    Write-Host "[1/6] Checking release prerequisites..." -ForegroundColor Cyan
    foreach ($command in @("git", "gh")) {
        if (-not (Get-Command $command -CommandType Application -ErrorAction SilentlyContinue)) {
            throw "$command is required but was not found on PATH."
        }
    }

    & gh auth status
    if ($LASTEXITCODE -ne 0) { throw "GitHub CLI authentication failed. Run gh auth login." }

    $branch = & git symbolic-ref --quiet --short HEAD
    if ($LASTEXITCODE -ne 0 -or -not $branch) { throw "A checked-out branch is required; detached HEAD cannot be released." }

    $repository = & gh repo view --json nameWithOwner --jq .nameWithOwner
    if ($LASTEXITCODE -ne 0 -or -not $repository) { throw "Could not determine the GitHub repository." }
    $encodedVersion = [System.Uri]::EscapeDataString($Version)
    $matchingTags = @( & gh api "repos/$repository/git/matching-refs/tags/$encodedVersion" --jq '.[].ref' )
    if ($LASTEXITCODE -ne 0) { throw "Could not check existing GitHub tags." }
    if ($matchingTags -ccontains "refs/tags/$Version") {
        throw "Tag $Version already exists on GitHub; refusing to publish a release for a different commit."
    }

    $changes = @( & git status --porcelain=v1 --untracked-files=all -- . ':(exclude)VERSION' )
    if ($LASTEXITCODE -ne 0) { throw "Could not check the working tree." }
    if ($changes.Count -gt 0) {
        Write-Host "The working tree contains other changes; they will be included in the archive if not excluded:" -ForegroundColor Yellow
        $changes | ForEach-Object { Write-Host $_ -ForegroundColor Yellow }
        if ((Read-Host "Continue with these changes? [y/N]") -notmatch '^(y|yes)$') {
            throw "Release cancelled because the working tree is not clean."
        }
    }

    Write-Host "[2/6] Writing VERSION..." -ForegroundColor Cyan
    [System.IO.File]::WriteAllText((Join-Path $root "VERSION"), "$Version`n", $utf8)

    Write-Host "[3/6] Preparing staging directory..." -ForegroundColor Cyan
    if (Test-Path -LiteralPath $dist) {
        $distItem = Get-Item -LiteralPath $dist -Force
        if (-not $distItem.PSIsContainer -or ($distItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
            throw "dist must be a regular directory, not a file or link."
        }
    } else {
        New-Item -ItemType Directory -Path $dist | Out-Null
    }
    if (Test-Path -LiteralPath $stage) {
        $stageItem = Get-Item -LiteralPath $stage -Force
        if (-not $stageItem.PSIsContainer -or ($stageItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
            throw "dist\stage must be a regular directory, not a file or link."
        }
        Remove-Item -LiteralPath $stage -Recurse -Force
    }
    New-Item -ItemType Directory -Path $stage | Out-Null
    Copy-ReleaseDirectory -Source $root -Destination $stage

    Write-Host "[4/6] Normalizing text files and creating archive..." -ForegroundColor Cyan
    Get-ChildItem -LiteralPath $stage -File -Recurse -Force | Where-Object {
        $_.Extension -in @(".sh", ".py", ".cfg", ".json")
    } | ForEach-Object {
        $text = [System.IO.File]::ReadAllText($_.FullName, $utf8)
        [System.IO.File]::WriteAllText($_.FullName, $text.Replace("`r`n", "`n"), $utf8)
    }
    $stageItems = @(Get-ChildItem -LiteralPath $stage -Force | ForEach-Object { $_.FullName })
    Compress-Archive -LiteralPath $stageItems -DestinationPath $archive -Force

    Write-Host "[5/6] Committing and pushing $Version on $branch..." -ForegroundColor Cyan
    & git add -- VERSION
    if ($LASTEXITCODE -ne 0) { throw "Failed to stage VERSION." }
    & git diff --cached --quiet -- VERSION
    if ($LASTEXITCODE -ne 0) {
        & git commit --only -m "chore(release): $Version" -- VERSION
        if ($LASTEXITCODE -ne 0) { throw "Failed to commit VERSION; no release was created." }
    }
    $commit = & git rev-parse HEAD
    if ($LASTEXITCODE -ne 0) { throw "Failed to determine the release commit." }
    $remote = & git config --get "branch.$branch.remote"
    if ($LASTEXITCODE -eq 1) { $remote = "origin" }
    elseif ($LASTEXITCODE -ne 0) { throw "Could not determine the push remote." }
    if ($remote -eq ".") { throw "The branch tracks a local repository, not a push remote." }
    & git push $remote "HEAD:refs/heads/$branch"
    if ($LASTEXITCODE -ne 0) { throw "Push failed; the release commit remains local and no release was created." }

    Write-Host "[6/6] Creating GitHub release..." -ForegroundColor Cyan
    $releaseArguments = @("release", "create", $Version, $archive, "--repo", $repository, "--target", $commit,
        "--title", "SlabZero Launcher $Version", "--notes", $Notes)
    if ($PreRelease) { $releaseArguments += "--prerelease" }
    & gh @releaseArguments
    if ($LASTEXITCODE -ne 0) { throw "Release creation failed after pushing commit $commit." }
    $releaseUrl = & gh release view $Version --repo $repository --json url --jq .url
    if ($LASTEXITCODE -ne 0 -or -not $releaseUrl) { throw "Release was created, but its URL could not be retrieved." }
    Write-Host "Release published: $releaseUrl" -ForegroundColor Green
} finally {
    Pop-Location
}
