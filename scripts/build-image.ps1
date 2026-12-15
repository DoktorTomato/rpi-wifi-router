<#
.SYNOPSIS
    Windows PowerShell wrapper to build the Raspberry Pi 4 Wi-Fi Router Buildroot image via Docker.
.EXAMPLE
    .\scripts\build-image.ps1 -CheckConfig
.EXAMPLE
    .\scripts\build-image.ps1 -SshKeyPath "$HOME\.ssh\id_ed25519.pub"
.EXAMPLE
    .\scripts\build-image.ps1 -RebuildApp
#>
[CmdletBinding()]
param(
    [switch]$CheckConfig,
    [switch]$SkipUiBuild,
    [switch]$RebuildApp,
    [switch]$Menuconfig,
    [switch]$NoCompress,
    [string]$SshKeyPath = "",
    [string]$RootPassword = "",
    [switch]$AllowSshPassword,
    [string]$ImageName = "rpi4-router-sdcard",
    [string]$DockerImage = "rpi-wifi-router-builder:2025.02"
)

$ErrorActionPreference = "Stop"

$RepoDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$DockerfileDir = Join-Path $RepoDir "buildroot\docker"
$Dockerfile = Join-Path $DockerfileDir "Dockerfile"

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw "Docker is required on Windows. Install Docker Desktop (with WSL2 backend) and retry."
}

Write-Host ">>> Building Docker builder image ($DockerImage)..." -ForegroundColor Cyan
docker build -t $DockerImage -f $Dockerfile $DockerfileDir
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

foreach ($vol in @("rpi-router-br-src", "rpi-router-br-dl", "rpi-router-br-out", "rpi-router-br-ui")) {
    docker volume create $vol | Out-Null
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

# Ensure named volumes are writable by the non-root builder user inside the container
docker run --rm --user root `
    -v rpi-router-br-src:/br/src `
    -v rpi-router-br-dl:/br/dl `
    -v rpi-router-br-out:/br/out `
    -v rpi-router-br-ui:/br/ui-build `
    $DockerImage `
    chown -R builder:builder /br/src /br/dl /br/out /br/ui-build
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$dockerArgs = @(
    "run", "--rm"
)
if ($Menuconfig) {
    $dockerArgs += "-it"
}

$dockerArgs += @(
    "-v", "${RepoDir}:/workspace",
    "-v", "rpi-router-br-src:/br/src",
    "-v", "rpi-router-br-dl:/br/dl",
    "-v", "rpi-router-br-out:/br/out",
    "-v", "rpi-router-br-ui:/br/ui-build"
)

if ($SshKeyPath) {
    if (-not (Test-Path -LiteralPath $SshKeyPath)) {
        throw "SSH public key file not found: $SshKeyPath"
    }
    $sshKeyContent = (Get-Content -LiteralPath $SshKeyPath -Raw).Trim()
    $dockerArgs += @("-e", "SSH_AUTHORIZED_KEYS=$sshKeyContent")
}
if ($RootPassword) {
    $dockerArgs += @("-e", "ROOT_PASSWORD=$RootPassword")
}
if ($AllowSshPassword) {
    $dockerArgs += @("-e", "ALLOW_SSH_PASSWORD=1")
}

$innerArgs = @(
    "bash", "/workspace/scripts/build-image.sh",
    "--work-dir", "/br",
    "--output-dir", "/workspace/dist",
    "--image-name", $ImageName
)
if ($CheckConfig) { $innerArgs += "--check-config" }
if ($SkipUiBuild) { $innerArgs += "--skip-ui-build" }
if ($RebuildApp)  { $innerArgs += "--rebuild-app" }
if ($Menuconfig)  { $innerArgs += "--menuconfig" }
if ($NoCompress)  { $innerArgs += "--no-compress" }

Write-Host ">>> Running Buildroot inside Docker..." -ForegroundColor Cyan
& docker @dockerArgs $DockerImage @innerArgs
exit $LASTEXITCODE
