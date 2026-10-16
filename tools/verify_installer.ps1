param([Parameter(Mandatory=$true)][string]$Installer, [switch]$Isolated, [ValidateSet('arm64','x64')][string]$Arch='arm64')
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$installerPath = (Resolve-Path -LiteralPath $Installer).Path
$target = Join-Path $root "build\installer-verification-$Arch"
$uninstallKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{D6D88B86-7EA2-4B2D-B774-8899D542ACD1}_is1'
$sessionClass = 'ConcordantAtelier.VELUM.Session'
$group = 'VELUM'
$productionCommandKey = 'HKCU:\Software\Classes\ConcordantAtelier.VELUM.Session\shell\open\command'
$originalCommand = if (Test-Path -LiteralPath $productionCommandKey) { (Get-Item -LiteralPath $productionCommandKey).GetValue('') } else { $null }
$extensionKey = 'HKCU:\Software\Classes\.velum'
$originalDefault = if (Test-Path -LiteralPath $extensionKey) { (Get-Item -LiteralPath $extensionKey).GetValue('') } else { $null }
if ($Isolated) {
    # Same payload/definition with a test-only AppId, group and ProgID. Never
    # replace the normal install or the user's default .velum association.
    $testId = if ($Arch -eq 'arm64') { '{B57F1F5D-C846-487E-9B7A-495FCD674F43}' } else { '{064EF7BA-9BB4-443F-A840-F7E9AD029B51}' }
    $uninstallKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\${testId}_is1"
    $sessionClass = "ConcordantAtelier.VELUM.Verification.$Arch.Session"
    $group = "VELUM Verification $Arch"
    $version = [regex]::Match([IO.File]::ReadAllText((Join-Path $root 'pyproject.toml')), '(?m)^version = "([^"]+)"').Groups[1].Value
    if (!$version) { throw 'Project version was not found.' }
    $payload = Join-Path $root "release\VELUM-$version-windows-$Arch"
    if (!(Test-Path -LiteralPath (Join-Path $payload 'VELUM.exe'))) { throw 'Versioned portable payload is missing.' }
    $setupFolder = Join-Path $root "build\installer-verification-setup-$Arch"
    New-Item -ItemType Directory -Path $setupFolder -Force | Out-Null
    $compiler = Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'
    & $compiler '/DVerificationInstall=1' "/DAppArch=$Arch" "/DAppVersion=$version" "/DReleaseDir=$payload" "/DOutputDir=$setupFolder" (Join-Path $root 'deployment\velum.iss')
    if ($LASTEXITCODE -ne 0) { throw 'Isolated installer compilation failed.' }
    $installerPath = Join-Path $setupFolder "VELUM-$version-Setup-windows-$Arch-Verification.exe"
}
if ((Test-Path -LiteralPath $target) -or (Test-Path -LiteralPath $uninstallKey) -or (Test-Path "HKCU:\Software\Classes\$sessionClass") -or (!$Isolated -and (Test-Path -LiteralPath $extensionKey))) {
    throw 'An existing VELUM install/association or test directory must be inspected before this isolated test.'
}
$log = Join-Path $root "build\installer-test-$Arch.log"
$arguments = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/DIR=`"$target`"", '/TASKS="sessionassociation"', "/LOG=`"$log`"")
$install = Start-Process -FilePath $installerPath -ArgumentList $arguments -WindowStyle Hidden -Wait -PassThru
if ($install.ExitCode -ne 0) { throw "Installer exit code: $($install.ExitCode)" }
$exe = Join-Path $target 'VELUM.exe'
$shortcutPath = Join-Path ([Environment]::GetFolderPath('StartMenu')) "Programs\$group\VELUM.lnk"
$uninstaller = Join-Path $target 'unins000.exe'
$verified = $false
try {
    if (!(Test-Path -LiteralPath $exe) -or !(Test-Path -LiteralPath $shortcutPath) -or !(Test-Path -LiteralPath $uninstallKey)) { throw 'Missing installed executable, shortcut or uninstall registration.' }
    $shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcutPath)
    if ($shortcut.TargetPath -ne $exe) { throw 'Shortcut points to the wrong executable.' }
    $association = (Get-Item "HKCU:\Software\Classes\$sessionClass\shell\open\command").GetValue('')
    if ($association -ne "`"$exe`" `"%1`"") { throw 'Incorrect session association command.' }
    $checks = @((Join-Path $root 'tools\verify_release.py'), '--exe', $exe, '--arch', $Arch, '--report', (Join-Path $root "build\installed-verification-$Arch.json"))
    if (!$Isolated) { $checks += '--shell-session' }
    $environmentName = if ($Arch -eq 'arm64') { '.venv' } else { '.venv-x64' }
    & (Join-Path $root "$environmentName\Scripts\python.exe") @checks
    if ($LASTEXITCODE -ne 0) { throw 'Installed application verification failed.' }
    # These are synthetic user-file sentinels, never personal documents.
    Set-Content -LiteralPath (Join-Path $target 'user-created.pdf') -Value 'Synthetic uninstall preservation sentinel'
    Set-Content -LiteralPath (Join-Path $target 'user-created.velum') -Value 'Synthetic uninstall preservation sentinel'
    $verified = $true
} finally {
    if (Test-Path -LiteralPath $uninstaller) {
        $uninstallLog = Join-Path $root "build\uninstaller-test-$Arch.log"
        $uninstall = Start-Process -FilePath $uninstaller -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/LOG=`"$uninstallLog`"") -WindowStyle Hidden -Wait -PassThru
        if ($uninstall.ExitCode -ne 0) { throw "Uninstaller exit code: $($uninstall.ExitCode)" }
    }
}
if (!$verified) { throw 'Installation verification did not complete.' }
if ((Test-Path -LiteralPath $exe) -or (Test-Path -LiteralPath $shortcutPath) -or (Test-Path -LiteralPath $uninstallKey) -or (Test-Path "HKCU:\Software\Classes\$sessionClass")) { throw 'Uninstall left application registration or executable behind.' }
if ($Isolated) {
    $currentCommand = if (Test-Path -LiteralPath $productionCommandKey) { (Get-Item -LiteralPath $productionCommandKey).GetValue('') } else { $null }
    $currentDefault = if (Test-Path -LiteralPath $extensionKey) { (Get-Item -LiteralPath $extensionKey).GetValue('') } else { $null }
    if ($currentCommand -ne $originalCommand -or $currentDefault -ne $originalDefault) { throw 'The production .velum association was changed by the isolated test.' }
}
foreach ($name in @('user-created.pdf', 'user-created.velum')) {
    $sentinel = Join-Path $target $name
    if (!(Test-Path -LiteralPath $sentinel)) { throw "Uninstall removed user file: $name" }
    Remove-Item -LiteralPath $sentinel
}
# Non-recursive removal succeeds only if no unexpected contents remain.
if (Get-ChildItem -LiteralPath $target -Force) { throw 'Unexpected contents remain in the isolated install directory.' }
Remove-Item -LiteralPath $target
@{architecture=$Arch; install='passed'; launch='passed'; shortcut='passed'; registered_session_command='passed'; default_association_preserved=[bool]$Isolated; uninstall='passed'; user_files_preserved=$true; isolated=[bool]$Isolated} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $root "build\installer-verification-$Arch.json")
Write-Output 'Install, shortcut, registered session command, sanitized launches, uninstall and user-file preservation passed.'
