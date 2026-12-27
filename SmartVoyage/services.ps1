# start.ps1 与 stop.ps1 点加载此文件。标记仅用于定位本目录的进程。
$Root = $PSScriptRoot
$Parent = Split-Path -Parent $Root
$Runtime = Join-Path $Root 'runtime'
$Logs = Join-Path $Runtime 'logs'
$LocalRecord = Join-Path $Runtime 'mysql.json'
$WebRecord = Join-Path $Runtime 'web-port.txt'
New-Item -ItemType Directory -Force -Path $Logs | Out-Null
$Services = [ordered]@{
    'weather-mcp' = @(8002, 'SmartVoyage.mcp_server.mcp_weather_server')
    'ticket-mcp'  = @(8001, 'SmartVoyage.mcp_server.mcp_ticket_server')
    'knowledge-mcp' = @(8004, 'SmartVoyage.mcp_server.mcp_knowledge_server')
    'order-mcp'   = @(8003, 'SmartVoyage.mcp_server.mcp_order_server')
    'weather-a2a' = @(5005, 'SmartVoyage.a2a_server.weather_server')
    'ticket-a2a'  = @(5006, 'SmartVoyage.a2a_server.ticket_server')
    'order-a2a'   = @(5007, 'SmartVoyage.a2a_server.order_server')
    'api'         = @(8010, 'SmartVoyage.api.main')  # 专家就绪后启动 API，停止时先关网页再关 API。
    'web'         = @(8501, 'streamlit')
}

function Get-VoyagePython {
    $hint = Join-Path $Runtime 'python-path.txt'
    if ($env:SMARTVOYAGE_PYTHON) { $path = $env:SMARTVOYAGE_PYTHON }
    elseif (Test-Path -LiteralPath $hint) { $path = (Get-Content -LiteralPath $hint -First 1).Trim() }
    else {
        $path = Join-Path $Parent '.venv\Scripts\python.exe'
        if (!(Test-Path -LiteralPath $path)) { $path = (Get-Command python.exe -CommandType Application).Source }
    }
    return (Get-Item -LiteralPath $path -ErrorAction Stop).FullName
}

function Get-VoyageListener([int]$Port) {
    # 先做轻量检测；仅在端口打开时查询所属进程。
    $listeners = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
    if ($listeners.Port -contains $Port) {
        Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop |
            Select-Object -ExpandProperty OwningProcess -Unique
    }
}

function Get-VoyageProcess([string]$Name) {
    $file = Join-Path $Runtime "$Name.id"
    if (!(Test-Path -LiteralPath $file)) { return }
    $tag = Get-Content -LiteralPath $file -First 1
    if ($tag -notmatch '^[0-9a-f]{32}$') { throw "Invalid launch marker: $file" }
    $module = $Services[$Name][1]
    # Windows 虚拟环境可能同时有启动器和实际监听的子进程，两者均携带本次标记。
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object {
        $_.CommandLine -like "*-X smartvoyage=$tag -m $module*" -and
        ($Name -ne 'web' -or $_.CommandLine.Contains('SmartVoyage/app.py'))
    }
}

function Stop-VoyageService([string]$Name) {
    $file = Join-Path $Runtime "$Name.id"
    if (!(Test-Path -LiteralPath $file)) { return }
    $owned = @(Get-VoyageProcess $Name)
    foreach ($item in ($owned | Sort-Object CreationDate -Descending)) {
        $proc = Get-Process -Id $item.ProcessId -ErrorAction SilentlyContinue
        if (!$proc) { continue }
        if ([Math]::Abs(($proc.StartTime - $item.CreationDate).TotalMilliseconds) -gt 2) {
            throw "Process changed: $Name"
        }
        Stop-Process -InputObject $proc -ErrorAction Stop
        if (!$proc.WaitForExit(10000)) { throw "Stop timeout: $Name" }
    }
    if (Get-VoyageProcess $Name) { throw "Still running: $Name" }
    Remove-Item -LiteralPath $file
    Write-Host "[$Name] stopped"
}

function Stop-VoyageMySQL {
    # Compose 和用户预先运行的 MySQL 不属于本脚本的本地 mysqld 记录。
    if (!(Test-Path -LiteralPath $LocalRecord)) { return }
    $entry = Get-Content -LiteralPath $LocalRecord -Raw | ConvertFrom-Json
    $proc = Get-Process -Id $entry.id -ErrorAction SilentlyContinue
    if ($proc) {
        if ($proc.Path -ne $entry.bin -or "$($proc.StartTime.Ticks)" -ne $entry.ticks -or
            @(Get-VoyageListener 3309) -notcontains $proc.Id) { throw 'Unverified local MySQL owner' }
        $python = Get-VoyagePython
        & $python -B -m SmartVoyage.utils.check_services shutdown
        if ($LASTEXITCODE -ne 0 -or !$proc.WaitForExit(30000)) { throw 'MySQL shutdown not confirmed' }
    }
    Remove-Item -LiteralPath $LocalRecord
}
