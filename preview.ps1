$ErrorActionPreference = "Stop"
$docker = Get-Command docker.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1
$name = "slabzero-preview"
$root = $PSScriptRoot

$existing = & $docker.Source ps -a --filter "name=^/$name`$" --format "{{.Names}}"
if ($LASTEXITCODE -ne 0) { throw "Cannot connect to Docker. Start Docker Desktop and try again." }
if ($existing) { throw "A container named $name already exists. Stop it with: docker stop $name" }

Write-Host "Building the Linux preview..." -ForegroundColor Cyan
& $docker.Source build -t slabzero-preview:local (Join-Path $root "preview")
if ($LASTEXITCODE -ne 0) { throw "Docker preview build failed." }

$mounts = @()
foreach ($item in @("launcher.py", "controller_support.py", "aero_theme.py", "battery_monitor.py", "library_state.py", "storage_stats.py", "config", "content", "sfx")) {
    $mounts += @("--mount", "type=bind,source=$(Join-Path $root $item),target=/source/$item,readonly")
}
Write-Host "Starting the preview..." -ForegroundColor Cyan
& $docker.Source run -d --rm --init --name $name --cap-drop ALL `
    --security-opt no-new-privileges --publish "127.0.0.1:6080:6080" --publish "127.0.0.1:8080:8080" `
    @mounts slabzero-preview:local
if ($LASTEXITCODE -ne 0) { throw "Could not start the preview container." }

$url = "http://127.0.0.1:6080/vnc.html?autoconnect=1&resize=off&preview=$([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())"
$ready = $false
for ($attempt = 0; $attempt -lt 30; $attempt++) {
    try {
        $response = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 2
        if ($response.StatusCode -eq 200) {
            & $docker.Source exec $name pgrep -f "^/usr/bin/python3 -u launcher.py$" | Out-Null
            if ($LASTEXITCODE -eq 0) { $ready = $true; break }
        }
    } catch {
        Write-Verbose "Waiting for the preview: $_"
    }
    Start-Sleep -Seconds 1
}
if (-not $ready) {
    & $docker.Source logs $name
    throw "Preview did not become ready. Check Docker logs with: docker logs $name"
}
Write-Host "Preview ready: $url" -ForegroundColor Green
Write-Host "Stop it with: docker stop $name"
