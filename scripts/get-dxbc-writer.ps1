# Optional serializer for the ordered FXC backend. No installation or PATH changes.
$ErrorActionPreference = 'Stop'
$repository = Split-Path -Parent $PSScriptRoot
$folder = Join-Path $repository 'build\vkd3d'
$mirror = 'https://download.fedoraproject.org/pub/fedora/linux/releases/44/Everything/x86_64/os/Packages/m'
$packages = @(
    @{
        Name = 'mingw64-winpthreads-13.0.0-3.fc44.noarch.rpm'
        Library = 'libwinpthread-1.dll'
        SHA256 = '80EB2559EA2A3E0C165EA8A4813CD9BA80937B4BBE13A2318A7B3CBAF2DFAC43'
        PackageSHA256 = '376A5B2831B3C67FE9DA9BD7B360BF40C1530125F5F09C1F7F6628C0B93EF679'
    }
    @{
        Name = 'mingw64-libgcc-16.0.1-5.fc44.x86_64.rpm'
        Library = 'libgcc_s_seh-1.dll'
        SHA256 = '864CC874F4EF5774F8EA3132CC1F6145CE6DBAA238A7ACB706CB4988ABBF6D31'
        PackageSHA256 = 'CF62D1BEE3E8B2E8A65F775F2F5A34848C1C1C720597D0567FB6A3C6095A65BC'
    }
    @{
        Name = 'mingw64-vkd3d-1.17-2.fc44.noarch.rpm'
        Library = 'libvkd3d-shader-1.dll'
        SHA256 = '098CCD8A08045BD1267424CB6F1E3467CDDAA15691A35F6D6A37468A871CA93C'
        PackageSHA256 = '2327CB48BB8A44F5ECF162AC8574C66E0FEA5D3F3CC9352B2B39C83B9BF514E2'
    }
)
New-Item -ItemType Directory -Force -Path $folder | Out-Null
foreach ($package in $packages) {
    $target = Join-Path $folder $package.Library
    if (-not (Test-Path -LiteralPath $target)) {
        $rpm = Join-Path $folder $package.Name
        if (-not (Test-Path -LiteralPath $rpm)) {
            Invoke-WebRequest -UseBasicParsing -Uri "$mirror/$($package.Name)" -OutFile $rpm
        }
        if ((Get-FileHash -LiteralPath $rpm -Algorithm SHA256).Hash -ne $package.PackageSHA256) {
            throw "Unexpected package data at $rpm"
        }
        & tar.exe -xf $rpm -C $folder --strip-components 6 "./usr/x86_64-w64-mingw32/sys-root/mingw/bin/$($package.Library)"
        if ($LASTEXITCODE -ne 0) { throw "Cannot extract $rpm with tar.exe" }
    }
    if ((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -ne $package.SHA256) {
        throw "Unexpected library at $target"
    }
    Write-Output "Verified $target"
}
