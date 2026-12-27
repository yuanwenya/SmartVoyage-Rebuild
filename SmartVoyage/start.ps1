param([ValidateRange(1024,65535)][int]$WebPort = 8501, [switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
. (Join-Path $PSScriptRoot 'services.ps1')

function Start-VoyageDatabase {
    $local = $config.host -in @('localhost','127.0.0.1') -and $config.port -eq 3309
    $wait = 0
    if ($local -and !(Get-VoyageListener 3309)) {
        $wait = 120
        $hint = Join-Path $Runtime 'mysql-bin.txt'
        if (Test-Path -LiteralPath $hint) {
            $bin = (Get-Item -LiteralPath (Get-Content -LiteralPath $hint -First 1).Trim()).FullName
            $data = Join-Path $Runtime 'mysql-data'
            if (!(Test-Path -LiteralPath (Join-Path $data 'mysql'))) { throw 'Local MySQL is not initialized' }
            $baseDir = Split-Path -Parent (Split-Path -Parent $bin)
            $options = @('--port=3309','--bind-address=127.0.0.1','--console',
                ('--basedir="{0}"' -f $baseDir),('--datadir="{0}"' -f $data),
                '--character-set-server=utf8mb4','--collation-server=utf8mb4_unicode_ci')
            $proc = Start-Process -FilePath $bin -ArgumentList $options -WindowStyle Hidden -PassThru -RedirectStandardOutput "$Logs\mysql.out.log" -RedirectStandardError "$Logs\mysql.err.log"
            @{id=$proc.Id; ticks="$($proc.StartTime.Ticks)"; bin=$bin} | ConvertTo-Json | Set-Content -LiteralPath $LocalRecord -Encoding UTF8
        } else {
            docker compose -f "$Root\docker-compose.yml" up -d mysql
            if ($LASTEXITCODE -ne 0) { throw 'Compose MySQL failed' }
        }
    }
    & $python -B -m SmartVoyage.utils.check_services database $wait
    if ($LASTEXITCODE -ne 0) { throw 'Check the database credentials and R02 initialization' }
    Write-Host "[MySQL] $($config.host):$($config.port) four tables readable"
}

function Start-VoyageService([string]$Name) {
    $port, $module = $Services[$Name]
    $ids = @(Get-VoyageListener $port)
    if (!$ids.Count) {
        if (Get-VoyageProcess $Name) { throw "$Name is still starting. Stop it before restarting." }
        $tag = [guid]::NewGuid().ToString('N')
        Set-Content -LiteralPath "$Runtime\$Name.id" -Value $tag -Encoding ASCII
        $created.Add($Name)
        $options = "-B -u -X smartvoyage=$tag -m $module"
        if ($Name -eq 'web') {
            $options += " run SmartVoyage/app.py --server.headless=true --server.port=$port --server.address=127.0.0.1 --browser.gatherUsageStats=false"
        }
        $proc = Start-Process -FilePath $python -ArgumentList $options -WorkingDirectory $Parent -WindowStyle Hidden -PassThru -RedirectStandardOutput "$Logs\$Name.out.log" -RedirectStandardError "$Logs\$Name.err.log"
        $deadline = (Get-Date).AddSeconds(120)
        do {
            if ($proc.HasExited) { throw "$Name exited. See $Logs\$Name.err.log" }
            Start-Sleep -Milliseconds 400
            $ids = @(Get-VoyageListener $port)
        } until ($ids.Count -or (Get-Date) -ge $deadline)
    }
    $owned = @(Get-VoyageProcess $Name)
    if ($ids.Count -ne 1 -or $owned.ProcessId -notcontains $ids[0]) {
        throw "$Name port $port is unavailable or not owned by this project"
    }
    & $python -B -m SmartVoyage.utils.check_services $port
    if ($LASTEXITCODE -ne 0) { throw "$Name probe failed. See $Logs\$Name.err.log" }
    Write-Host "[$Name] ready port=$port pid=$($ids[0])"
}

Push-Location -LiteralPath $Parent
$created = New-Object 'System.Collections.Generic.List[string]'
try {
    # 独占运行目录，防止两个启动或停止脚本交错写入标记。
    $guard = [IO.File]::Open("$Runtime\services.lock",'OpenOrCreate','ReadWrite','None')
    $python = Get-VoyagePython
    Write-Host "Python: $python"
    $env:PYTHONPATH = $Parent
    $env:PYTHONIOENCODING = 'utf-8'
    $env:PYTHONUTF8 = '1'
    $json = & $python -B -m SmartVoyage.utils.check_services config
    if ($LASTEXITCODE -ne 0) { throw 'Invalid Python environment or model configuration' }
    $config = $json | ConvertFrom-Json
    $env:NO_PROXY = (@($env:NO_PROXY,'localhost','127.0.0.1',$config.gateway) -join ',').Trim(',')
    if (!$env:SSL_CERT_FILE) {
        $cert = & $python -B -c 'import certifi; print(certifi.where())'
        if ($cert -and (Test-Path -LiteralPath $cert)) { $env:SSL_CERT_FILE = $cert }
    }
    if ($WebPort -in 3309,6389,5005,5006,5007,8001,8002,8003,8004,8010,19530) { throw 'Web port overlaps a backend' }
    $Services['web'][0] = $WebPort
    # 先验证数据库，再按服务表顺序检查 MCP、A2A、API 和网页。
    Start-VoyageDatabase
    # 首次运行时初始化 E02，随后每次确认 Redis 可用。
    if (!(Test-Path -LiteralPath "$Runtime\redis.conf") -or !(Test-Path -LiteralPath "$Runtime\e02.ready")) {
        & $python -B -m SmartVoyage.utils.setup_e02
        if ($LASTEXITCODE -ne 0) { throw 'E02 setup failed' }
        Set-Content -LiteralPath "$Runtime\e02.ready" -Value '1' -Encoding ASCII
    }
    docker compose -f "$Root\docker-compose.yml" up -d redis
    if ($LASTEXITCODE -ne 0) { throw 'Redis startup failed' }
    & $python -B -m SmartVoyage.utils.check_services storage
    if ($LASTEXITCODE -ne 0) { throw 'E02 storage check failed' }
    & $python -B -m SmartVoyage.services.events  # 每次启动检查事件表。
    if ($LASTEXITCODE -ne 0) { throw 'E03 setup failed' }
    if (Test-Path -LiteralPath "$Runtime/knowledge.json") {
        docker compose -f "$Root/docker-compose.yml" up -d --wait milvus
        if ($LASTEXITCODE -ne 0) { throw 'Milvus startup failed' }
    }
    foreach ($name in $Services.Keys) { Start-VoyageService $name }
    Set-Content -LiteralPath $WebRecord -Value $WebPort -Encoding ASCII
} catch {
    $created.Reverse()
    foreach ($name in $created) { Stop-VoyageService $name }
    throw
} finally {
    if ($guard) { $guard.Dispose() }
    Pop-Location
}
$url = "http://127.0.0.1:$WebPort"
Write-Host "API docs: http://127.0.0.1:8010/docs"  # 输出交互式接口页面。
Write-Host "SmartVoyage ready: $url"
if (!$NoBrowser) { Start-Process $url }
