param(
    [string]$Python,
    [string]$AtTime,
    [string]$Days,
    [ValidateSet('Enable','Disable')][string]$Mode,
    [ValidateSet('Yes','No')][string]$Catchup
)
$ErrorActionPreference = 'Stop'
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$name = 'BatchDrop Discovery ' + $identity.User.Value
$description = 'BatchDrop local image discovery for ' + $PSScriptRoot
$existing = Get-ScheduledTask -TaskPath '\' | Where-Object { $_.TaskName -eq $name }
if ($existing -and $existing.Description -ne $description) { throw 'Task belongs to another installation.' }
if ($Mode -eq 'Disable') {
    if ($existing) { Unregister-ScheduledTask -TaskName $name -TaskPath '\' -Confirm:$false }
    return
}
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'Missing pythonw.exe' }
$when = [datetime]::ParseExact($AtTime,'HH:mm',[cultureinfo]::InvariantCulture)
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek ($Days.Split(',')) -At $when
$script = Join-Path $PSScriptRoot 'batchdrop.py'
$action = New-ScheduledTaskAction -Execute $Python -WorkingDirectory $PSScriptRoot -Argument ('"' + $script + '" discovery --scheduled')
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable:($Catchup -eq 'Yes')
$principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $name -TaskPath '\' -Description $description -Trigger $trigger -Action $action -Settings $settings -Principal $principal -Force | Out-Null
