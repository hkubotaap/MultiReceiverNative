$ErrorActionPreference = 'Stop'
$taskIdentity = [Security.Principal.WindowsIdentity]::GetCurrent()
$taskPrincipal = [Security.Principal.WindowsPrincipal]::new($taskIdentity)
if (-not $taskPrincipal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this script in an administrator PowerShell window.'
}
$taskProgram = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot 'native_ui/bin/web_receiver_native.exe')).Path
$taskRuleName = 'DCRReceiver-WebRecordings-LAN-9860'
$taskRule = Get-NetFirewallRule -Name $taskRuleName -ErrorAction SilentlyContinue
if (-not $taskRule) {
    New-NetFirewallRule -Name $taskRuleName -DisplayName 'MultiReceiver Web recordings (LAN TCP 9860)' -Direction Inbound -Action Allow -Enabled True -Profile Any -Program $taskProgram -Protocol TCP -LocalPort 9860 -RemoteAddress LocalSubnet | Out-Null
} else {
    Set-NetFirewallRule -Name $taskRuleName -Enabled True -Direction Inbound -Action Allow -Profile Any
    Get-NetFirewallRule -Name $taskRuleName | Get-NetFirewallApplicationFilter | Set-NetFirewallApplicationFilter -Program $taskProgram
    Get-NetFirewallRule -Name $taskRuleName | Get-NetFirewallPortFilter | Set-NetFirewallPortFilter -Protocol TCP -LocalPort 9860
    Get-NetFirewallRule -Name $taskRuleName | Get-NetFirewallAddressFilter | Set-NetFirewallAddressFilter -RemoteAddress LocalSubnet
}
# Windows' automatic per-program deny overrides even the narrow allow rule.
# Disable only inbound denies belonging to this exact executable.
Get-NetFirewallApplicationFilter -Program $taskProgram | Get-NetFirewallRule |
    Where-Object { $_.Direction -eq 'Inbound' -and $_.Action -eq 'Block' -and $_.Enabled -eq 'True' } |
    Disable-NetFirewallRule
Get-NetFirewallRule -Name $taskRuleName | Select-Object Name,Enabled,Direction,Action
