param([Parameter(Mandatory=$true)][string]$Installer)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$installerPath = (Resolve-Path -LiteralPath $Installer).Path
$target = Join-Path $root 'build\installer-verification'
$uninstallKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{D6D88B86-7EA2-4B2D-B774-8899D542ACD1}_is1'
if ((Test-Path -LiteralPath $target) -or (Test-Path -LiteralPath $uninstallKey) -or (Test-Path 'HKCU:\Software\Classes\ConcordantAtelier.VELUM.Session') -or (Test-Path 'HKCU:\Software\Classes\.velum')) {
    throw 'An existing VELUM install/association or test directory must be inspected before this isolated test.'
}
$log = Join-Path $root 'build\installer-test.log'
$arguments = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/DIR=`"$target`"", '/TASKS="sessionassociation"', "/LOG=`"$log`"")
$install = Start-Process -FilePath $installerPath -ArgumentList $arguments -WindowStyle Hidden -Wait -PassThru
if ($install.ExitCode -ne 0) { throw "Installer exit code: $($install.ExitCode)" }
$exe = Join-Path $target 'VELUM.exe'
$shortcutPath = Join-Path ([Environment]::GetFolderPath('StartMenu')) 'Programs\VELUM\VELUM.lnk'
$uninstaller = Join-Path $target 'unins000.exe'
$verified = $false
try {
    if (!(Test-Path -LiteralPath $exe) -or !(Test-Path -LiteralPath $shortcutPath) -or !(Test-Path -LiteralPath $uninstallKey)) { throw 'Missing installed executable, shortcut or uninstall registration.' }
    $shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcutPath)
    if ($shortcut.TargetPath -ne $exe) { throw 'Shortcut points to the wrong executable.' }
    $association = (Get-Item 'HKCU:\Software\Classes\ConcordantAtelier.VELUM.Session\shell\open\command').GetValue('')
    if ($association -ne "`"$exe`" `"%1`"") { throw 'Incorrect session association command.' }
    & (Join-Path $root '.venv\Scripts\python.exe') (Join-Path $root 'tools\verify_release.py') --exe $exe --report (Join-Path $root 'build\installed-verification.json')
    if ($LASTEXITCODE -ne 0) { throw 'Installed application verification failed.' }
    # These are synthetic user-file sentinels, never personal documents.
    Set-Content -LiteralPath (Join-Path $target 'user-created.pdf') -Value 'Synthetic uninstall preservation sentinel'
    Set-Content -LiteralPath (Join-Path $target 'user-created.velum') -Value 'Synthetic uninstall preservation sentinel'
    $verified = $true
} finally {
    if (Test-Path -LiteralPath $uninstaller) {
        $uninstallLog = Join-Path $root 'build\uninstaller-test.log'
        $uninstall = Start-Process -FilePath $uninstaller -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/LOG=`"$uninstallLog`"") -WindowStyle Hidden -Wait -PassThru
        if ($uninstall.ExitCode -ne 0) { throw "Uninstaller exit code: $($uninstall.ExitCode)" }
    }
}
if (!$verified) { throw 'Installation verification did not complete.' }
if ((Test-Path -LiteralPath $exe) -or (Test-Path -LiteralPath $shortcutPath) -or (Test-Path -LiteralPath $uninstallKey) -or (Test-Path 'HKCU:\Software\Classes\ConcordantAtelier.VELUM.Session')) { throw 'Uninstall left application registration or executable behind.' }
foreach ($name in @('user-created.pdf', 'user-created.velum')) {
    $sentinel = Join-Path $target $name
    if (!(Test-Path -LiteralPath $sentinel)) { throw "Uninstall removed user file: $name" }
    Remove-Item -LiteralPath $sentinel
}
# Non-recursive removal succeeds only if no unexpected contents remain.
if (Get-ChildItem -LiteralPath $target -Force) { throw 'Unexpected contents remain in the isolated install directory.' }
Remove-Item -LiteralPath $target
@{install='passed'; launch='passed'; shortcut='passed'; association='passed'; uninstall='passed'; user_files_preserved=$true} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $root 'build\installer-verification.json')
Write-Output 'Install, shortcut, .velum association, sanitized launches, uninstall and user-file preservation passed.'
