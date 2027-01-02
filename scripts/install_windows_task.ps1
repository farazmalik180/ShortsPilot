param(
    [string]$TaskName = "ShortsPilot Daily 7PM PKT",
    [string]$TriggerTime = "14:00",
    [ValidateSet("dry_run", "private_upload", "live")]
    [string]$Mode = "live"
)

$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RunnerScript = Join-Path $RepoRoot "scripts\run_scheduled_windows.ps1"
if (-not (Test-Path $RunnerScript)) {
    throw "Runner script missing: $RunnerScript"
}

$PsExe = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$ActionArgs = "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$RunnerScript`" -Mode $Mode"

$Action = New-ScheduledTaskAction -Execute $PsExe -Argument $ActionArgs -WorkingDirectory $RepoRoot
$Trigger = New-ScheduledTaskTrigger -Daily -At $TriggerTime
$Settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -WakeToRun `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 20)

$CurrentUser = "$env:USERDOMAIN\$env:USERNAME"
$Principal = New-ScheduledTaskPrincipal -UserId $CurrentUser -LogonType Interactive -RunLevel Limited

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Principal $Principal `
    -Description "ShortsPilot daily autonomous AI Short generator at $TriggerTime (schedules YouTube public release at 19:00 Asia/Karachi)." `
    -Force | Out-Null

Get-ScheduledTask -TaskName $TaskName | Select-Object TaskName, State, @{Name="NextRunTime";Expression={(Get-ScheduledTaskInfo -TaskName $_.TaskName).NextRunTime}}
