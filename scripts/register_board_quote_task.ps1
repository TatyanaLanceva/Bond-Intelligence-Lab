param(
    [Parameter(Mandatory=$true)][string]$Repository,
    [Parameter(Mandatory=$true)][string]$DataRoot,
    [Parameter(Mandatory=$true)][string]$Calendar,
    [Parameter(Mandatory=$true)][string]$Authorization,
    [string]$HealthDestination,
    [switch]$Install
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath $Repository).Path
$root = (Resolve-Path -LiteralPath $DataRoot).Path
$calendarPath = (Resolve-Path -LiteralPath $Calendar).Path
$authPath = (Resolve-Path -LiteralPath $Authorization).Path
$python = Join-Path $repo '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Pilot Python environment is missing.'
}
if (!(Test-Path -LiteralPath (Join-Path $repo 'examples\board_quote_operations.py') -PathType Leaf)) {
    throw 'Operational module is missing.'
}
$taskName = 'BondIntelligenceLab-QuoteCollector'
$argsText = '-m examples.board_quote_operations tick --root "{0}" --calendar "{1}" --authorization "{2}" --live --record-status' -f $root, $calendarPath, $authPath
if ($HealthDestination) {
    $health = (Resolve-Path -LiteralPath $HealthDestination).Path
    $argsText += ' --health-destination "{0}"' -f $health
}
$action = New-ScheduledTaskAction -Execute $python -Argument $argsText -WorkingDirectory $repo
$daily = New-ScheduledTaskTrigger -Daily -At '00:00'
$repeat = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 1) -RepetitionDuration (New-TimeSpan -Days 1)
$daily.Repetition = $repeat.Repetition
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -Disable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 2)
# Construct the actual Windows task definition even in preview mode.
$description = 'Local calendar-gated delayed quote collection without trading'
$definition = New-ScheduledTask -Action $action -Trigger $daily -Principal $principal -Settings $settings -Description $description
# The InputObject parameter set takes its description from the definition.
$registration = @{
    TaskName = $taskName
    InputObject = $definition
}
if (!$Install) {
    [pscustomobject]@{
        TaskName = $taskName
        Description = $definition.Description
        RegistrationParameters = @($registration.Keys | Sort-Object)
        Execute = $definition.Actions[0].Execute
        Arguments = $definition.Actions[0].Arguments
        WorkingDirectory = $definition.Actions[0].WorkingDirectory
        Installed = $false
        Enabled = [bool]$definition.Settings.Enabled
        StartWhenAvailable = [bool]$definition.Settings.StartWhenAvailable
        RepetitionInterval = [string]$definition.Triggers[0].Repetition.Interval
        ExecutionTimeLimit = [string]$definition.Settings.ExecutionTimeLimit
    } | ConvertTo-Json
    return
}
if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
    throw 'Task already exists; inspect it rather than overwrite.'
}
Register-ScheduledTask @registration | Out-Null
Get-ScheduledTask -TaskName $taskName | Select-Object TaskName, State
