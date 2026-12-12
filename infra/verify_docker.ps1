$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $RepoRoot

try {
    Write-Host "=== SkillBridge AI Docker Verification ===" -ForegroundColor Cyan

    $envPath = Join-Path $RepoRoot ".env"
    if (-not (Test-Path $envPath)) {
        throw ".env file not found at $envPath. Copy .env.example to .env first."
    }

    # Parse .env key=value pairs (ignoring comments and blank lines)
    $envVars = @{}
    foreach ($line in Get-Content $envPath) {
        $trimmed = $line.Trim()
        if ([string]::IsNullOrWhiteSpace($trimmed) -or $trimmed.StartsWith("#")) {
            continue
        }
        $parts = $trimmed -split "=", 2
        if ($parts.Count -eq 2) {
            $envVars[$parts[0].Trim()] = $parts[1].Trim()
        }
    }

    $pgUser = $envVars["POSTGRES_USER"]
    $pgPass = $envVars["POSTGRES_PASSWORD"]
    $pgDb = $envVars["POSTGRES_DB"]
    $pgPort = [int]($envVars["POSTGRES_PORT"])
    $dbUrl = $envVars["DATABASE_URL"]
    $redisPort = [int]($envVars["REDIS_PORT"])
    $minioUser = $envVars["MINIO_ROOT_USER"]
    $minioPass = $envVars["MINIO_ROOT_PASSWORD"]
    $minioApiPort = [int]($envVars["MINIO_API_PORT"])
    $minioConsolePort = [int]($envVars["MINIO_CONSOLE_PORT"])
    $minioBucket = $envVars["MINIO_BUCKET"]

    Write-Host "[1/6] Checking .env consistency..."
    if ($pgPort -ne 5433) {
        throw "Expected POSTGRES_PORT=5433, got '$pgPort'."
    }
    $expectedDbUrl = "postgresql+psycopg://${pgUser}:${pgPass}@localhost:${pgPort}/${pgDb}"
    if ($dbUrl -ne $expectedDbUrl) {
        throw "DATABASE_URL does not match POSTGRES_USER/POSTGRES_PASSWORD/POSTGRES_PORT/POSTGRES_DB."
    }
    if ($minioBucket -ne "skillbridge-evidence") {
        throw "Expected MINIO_BUCKET=skillbridge-evidence, got '$minioBucket'."
    }
    if ($minioUser -eq "minioadmin" -or $minioPass -eq "minioadmin") {
        throw "MinIO credentials in .env must be non-default."
    }
    Write-Host "  OK: .env variables, DATABASE_URL, and bucket '$minioBucket' are consistent." -ForegroundColor Green

    Write-Host "[2/6] Validating docker-compose.yml..."
    docker compose config --quiet
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose config failed."
    }
    Write-Host "  OK: docker compose config is valid." -ForegroundColor Green

    Write-Host "[3/6] Checking container statuses and health..."
    $services = @("skillbridge-postgres", "skillbridge-redis", "skillbridge-minio")
    foreach ($svc in $services) {
        $health = docker inspect --format "{{.State.Health.Status}}" $svc 2>$null
        if ($LASTEXITCODE -ne 0 -or $health.Trim() -ne "healthy") {
            throw "Container '$svc' is not healthy (status: '$health')."
        }
        Write-Host "  OK: $svc is healthy." -ForegroundColor Green
    }

    $initState = docker inspect --format "{{.State.Status}}:{{.State.ExitCode}}" skillbridge-minio-init 2>$null
    if ($LASTEXITCODE -ne 0 -or $initState.Trim() -ne "exited:0") {
        throw "Container 'skillbridge-minio-init' did not exit cleanly (state: '$initState')."
    }
    Write-Host "  OK: skillbridge-minio-init exited with code 0." -ForegroundColor Green

    Write-Host "[4/6] Checking host TCP port bindings..."
    foreach ($port in @($pgPort, $redisPort, $minioApiPort, $minioConsolePort)) {
        $client = New-Object System.Net.Sockets.TcpClient
        try {
            $async = $client.BeginConnect("127.0.0.1", $port, $null, $null)
            if (-not $async.AsyncWaitHandle.WaitOne(3000, $false)) {
                throw "Timeout connecting to 127.0.0.1:$port"
            }
            $client.EndConnect($async)
            Write-Host "  OK: Port $port is listening on 127.0.0.1." -ForegroundColor Green
        }
        finally {
            $client.Dispose()
        }
    }

    Write-Host "[5/6] Verifying PostgreSQL credentials and pgvector extension..."
    $pgResult = docker compose exec -T -e "PGPASSWORD=$pgPass" postgres psql -h 127.0.0.1 -U $pgUser -d $pgDb -tAc "SELECT extname || ':' || extversion FROM pg_extension WHERE extname = 'vector';"
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($pgResult)) {
        throw "Failed to query pgvector extension in PostgreSQL."
    }
    $vecDistance = docker compose exec -T -e "PGPASSWORD=$pgPass" postgres psql -h 127.0.0.1 -U $pgUser -d $pgDb -tAc "SELECT '[1,2,3]'::vector <-> '[1,2,4]'::vector;"
    if ($LASTEXITCODE -ne 0 -or $vecDistance.Trim() -ne "1") {
        throw "pgvector distance check failed (got '$vecDistance')."
    }
    Write-Host "  OK: PostgreSQL connected as '$pgUser' to '$pgDb' ($($pgResult.Trim())), vector distance check = $($vecDistance.Trim())." -ForegroundColor Green

    Write-Host "[6/6] Verifying Redis PING and MinIO health + bucket '$minioBucket'..."
    $redisPong = docker compose exec -T redis redis-cli ping
    if ($LASTEXITCODE -ne 0 -or $redisPong.Trim() -ne "PONG") {
        throw "Redis ping failed (got '$redisPong')."
    }
    Write-Host "  OK: Redis responded PONG." -ForegroundColor Green

    $minioLive = Invoke-WebRequest -Uri "http://127.0.0.1:${minioApiPort}/minio/health/live" -UseBasicParsing -TimeoutSec 5
    if ($minioLive.StatusCode -ne 200) {
        throw "MinIO health endpoint returned HTTP $($minioLive.StatusCode)."
    }
    Write-Host "  OK: MinIO live health endpoint returned HTTP 200." -ForegroundColor Green

    $networkName = (docker inspect --format "{{range `$k, `$v := .NetworkSettings.Networks}}{{`$k}}{{end}}" skillbridge-minio).Trim()
    docker run --rm --network $networkName --entrypoint /bin/sh pgsty/mc:RELEASE.2026-11-12T00-00-00Z -c "mc alias set local http://minio:9000 '$minioUser' '$minioPass' >/dev/null && mc stat local/$minioBucket >/dev/null"
    if ($LASTEXITCODE -ne 0) {
        throw "MinIO bucket '$minioBucket' does not exist or is not accessible."
    }
    Write-Host "  OK: MinIO bucket '$minioBucket' exists and is accessible." -ForegroundColor Green

    Write-Host ""
    Write-Host "ALL DOCKER INFRASTRUCTURE CHECKS PASSED." -ForegroundColor Green
    exit 0
}
catch {
    Write-Host ""
    Write-Host "VERIFICATION FAILED: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
finally {
    Pop-Location
}
