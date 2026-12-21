param(
    [string]$Python,
    [string]$AtTime,
    [string]$Days,
    [ValidateSet('Enable','Disable')][string]$Mode,
    [ValidateSet('Yes','No')][string]$Catchup,
    [string]$ConfirmedTask
)
$ErrorActionPreference = 'Stop'
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$name = 'BatchDrop Discovery ' + $identity.User.Value
$description = 'BatchDrop local image discovery for ' + $PSScriptRoot
try {
    $existing = Get-ScheduledTask -TaskPath '\' | Where-Object { $_.TaskName -eq $name }
} catch { exit 21 }
if ($existing) {
    # Only recognize the exact one-action discovery task created by BatchDrop.
    $actions = @($existing.Actions)
    $folder = [string]$actions[0].WorkingDirectory
    if ($actions.Count -ne 1 -or $folder -notmatch '^[A-Za-z]:\\[^"\r\n]+$' -or
        $existing.Description -ne ('BatchDrop local image discovery for ' + $folder) -or
        $actions[0].Execute -notmatch '^[A-Za-z]:\\.*\\pythonw\.exe$' -or
        $actions[0].Arguments -cne ('"' + $folder + '\batchdrop.py" discovery --scheduled')) { exit 22 }
    if ($existing.State -eq 'Running' -or $existing.State -eq 'Queued') { exit 23 }
    if ($folder -ne $PSScriptRoot) {
        $token = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($folder))
        if (-not $ConfirmedTask) {
            [Console]::WriteLine('BD_FOLDER=' + $token)
            exit 24
        }
        if ($ConfirmedTask -cne $token) { exit 25 }
    } elseif ($ConfirmedTask) { exit 25 }
} elseif ($ConfirmedTask) { exit 25 }
if ($Mode -eq 'Disable') {
    try {
        if ($existing) { Unregister-ScheduledTask -TaskName $name -TaskPath '\' -Confirm:$false }
    } catch { exit 26 }
    return
}
if (-not (Test-Path -LiteralPath $Python -PathType Leaf) -or
    -not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'batchdrop.py') -PathType Leaf)) { exit 27 }
$when = [datetime]::ParseExact($AtTime,'HH:mm',[cultureinfo]::InvariantCulture)
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek ($Days.Split(',')) -At $when
$script = Join-Path $PSScriptRoot 'batchdrop.py'
$action = New-ScheduledTaskAction -Execute $Python -WorkingDirectory $PSScriptRoot -Argument ('"' + $script + '" discovery --scheduled')
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable:($Catchup -eq 'Yes')
$principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
try {
    Register-ScheduledTask -TaskName $name -TaskPath '\' -Description $description -Trigger $trigger -Action $action -Settings $settings -Principal $principal -Force | Out-Null
} catch { exit 28 }
