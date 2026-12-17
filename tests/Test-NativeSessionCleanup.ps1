$ErrorActionPreference='Stop'
$source=Join-Path (Split-Path $PSScriptRoot -Parent) 'Start ZipVoice Native.ps1'
$parseErrors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($source,[ref]$null,[ref]$parseErrors)
if($parseErrors.Count){throw 'Native PowerShell source does not parse'}
. $source -Action Start -ConfigPath 'synthetic-config.json' -NoBrowser

function Assert-True {param([bool]$Condition,[string]$Message) if(-not $Condition){throw $Message}}
function Read-NativeProfile {
 param([string]$Path,[string]$Template)
 return [pscustomobject]@{Distro='synthetic';Port=8026;EngineBuildTimeoutSeconds=7200;
  StartupTimeoutSeconds=7800;StopTimeoutSeconds=60;LaunchBrowser=$false}
}
function Invoke-OwnedNative {
 param([string]$FilePath,[string[]]$Arguments,[string]$InputText='',[int]$TimeoutMilliseconds=30000)
 return [pscustomobject]@{ExitCode=0;Output='/synthetic/controller.py';Error=''}
}
function Get-ReadinessCurl { return 'synthetic-curl' }

$script:Action='Start';$script:ConfigPath='synthetic-config.json';$script:NoBrowser=$true
if(-not $env:SystemRoot){$env:SystemRoot='C:\Windows'}
$script:Calls=[Collections.Generic.List[object]]::new()
$script:Mode='start-fails-before-ownership'
$script:SessionId='0123456789abcdef0123456789abcdef'
function Invoke-NativeControl {
 param($Profile,[string]$Helper,[string]$ControlAction,[string]$ExpectedSessionId)
 $script:Calls.Add([pscustomobject]@{Action=$ControlAction;ExpectedSessionId=$ExpectedSessionId})
 if($ControlAction -eq 'Start'){
  if($script:Mode -eq 'start-fails-before-ownership'){throw 'Another native control operation is active'}
  return [pscustomobject]@{phase='stopped';ready=$false;created_session_id=$script:SessionId;log='synthetic'}
 }
 return [pscustomobject]@{phase='stopped';ready=$false}
}

$firstFailure=$null
try {Invoke-NativeMain} catch {$firstFailure=$_.Exception.Message}
Assert-True ((@($script:Calls | ForEach-Object Action) -join ',') -eq 'Start') ("Unexpected failed-Start actions: " + ($script:Calls | ConvertTo-Json -Compress) + "; failure=$firstFailure")

$script:Calls.Clear();$script:Mode='created-session-fails-readiness'
try {Invoke-NativeMain} catch { }
$stopCalls=@($script:Calls | Where-Object Action -eq 'Stop')
Assert-True ($stopCalls.Count -eq 1) 'The created session was not cleaned up after its readiness failure'
Assert-True ($stopCalls[0].ExpectedSessionId -ceq $script:SessionId) 'Cleanup did not carry the exact created session identity'
Write-Output 'PASS native failure cleanup is tied to the session created by this launch'
