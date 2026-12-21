# Restart the local 8017 service with the model key already saved in the
# current user's environment. Never prints or writes the key.
#
# Usage (cwd = cooking-planner):
#   powershell -ExecutionPolicy Bypass -File tools\restart_server.ps1

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$port = 8017

$listeners = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
foreach ($listener in $listeners) {
    $proc = Get-Process -Id $listener.OwningProcess -ErrorAction SilentlyContinue
    if ($proc -and $proc.ProcessName -match '^(python|pythonw|py)$') {
        Stop-Process -Id $proc.Id -Force
        Write-Host "Stopped the old 8017 service (PID $($proc.Id))."
    }
    else {
        Write-Warning "Port 8017 is owned by PID $($listener.OwningProcess); left it alone."
        exit 1
    }
}

$key = [Environment]::GetEnvironmentVariable('MEALPLAN_MODEL_API_KEY', 'User')
if ([string]::IsNullOrWhiteSpace($key)) {
    throw 'MEALPLAN_MODEL_API_KEY is not set for this user.'
}
$env:MEALPLAN_MODEL_API_KEY = $key
$env:MEALPLAN_MODEL_NAME = 'deepseek-chat'
$env:MEALPLAN_MODEL_BASE_URL = 'https://api.deepseek.com'

Start-Process -FilePath 'py' -ArgumentList @('-m', 'mealplan.server') `
    -WorkingDirectory $projectRoot -WindowStyle Hidden

$deadline = (Get-Date).AddSeconds(25)
while ((Get-Date) -lt $deadline) {
    $ok = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($ok) {
        Write-Host "Server is listening on http://127.0.0.1:$port"
        exit 0
    }
    Start-Sleep -Milliseconds 500
}
Write-Warning 'Server did not open port 8017 in 25s.'
exit 1
