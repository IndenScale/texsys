[CmdletBinding()]
param(
  [string]$Version = "0.1.1",
  [string]$FromLocal = "",
  [string]$ReleaseBase = "https://github.com/IndenScale/texsys/releases/download",
  [string]$Prefix = $(Join-Path $env:LOCALAPPDATA "TexSys"),
  [switch]$Uninstall
)

$ErrorActionPreference = "Stop"

$VenvDir = Join-Path $Prefix "venv"
$BinDir = Join-Path $Prefix "bin"
$ShimPath = Join-Path $BinDir "texsys.cmd"

if ($Uninstall) {
  if (Test-Path $ShimPath) { Remove-Item -Force $ShimPath }
  if (Test-Path $VenvDir) { Remove-Item -Recurse -Force $VenvDir }
  Write-Host "已卸载 texsys CLI（$Prefix）。"
  exit 0
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
  Write-Error "未检测到 uv。请先运行: powershell -ExecutionPolicy ByPass -c `"irm https://astral.sh/uv/install.ps1 | iex`""
  exit 1
}

$WorkDir = Join-Path ([System.IO.Path]::GetTempPath()) ("texsys-install-" + [System.Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $WorkDir | Out-Null

try {
  $ArchiveName = "texsys-cli-$Version-wheels.tar.gz"
  if ($FromLocal) {
    if (-not (Test-Path $FromLocal)) {
      throw "找不到本地安装归档: $FromLocal"
    }
    $ArchivePath = (Resolve-Path $FromLocal).Path
  } else {
    $ArchiveUrl = "$($ReleaseBase.TrimEnd('/'))/v$Version/$ArchiveName"
    $ArchivePath = Join-Path $WorkDir $ArchiveName
    Write-Host "正在下载 $ArchiveUrl ..."
    Invoke-WebRequest -Uri $ArchiveUrl -OutFile $ArchivePath -UseBasicParsing
  }

  $StageDir = Join-Path $WorkDir "bundle"
  New-Item -ItemType Directory -Path $StageDir | Out-Null
  tar -xzf $ArchivePath -C $StageDir

  $WheelsDir = Join-Path $StageDir "wheels"
  $ConstraintsPath = Join-Path $StageDir "constraints.txt"
  $PackagesPath = Join-Path $StageDir "packages.txt"
  if (-not (Test-Path $WheelsDir) -or -not (Test-Path $ConstraintsPath) -or -not (Test-Path $PackagesPath)) {
    throw "安装归档缺少 wheels、constraints.txt 或 packages.txt。"
  }

  New-Item -ItemType Directory -Force -Path $Prefix | Out-Null
  New-Item -ItemType Directory -Force -Path $BinDir | Out-Null

  Write-Host "正在创建独立 Python 3.12 环境：$VenvDir"
  & uv venv --python 3.12 --clear $VenvDir | Out-Null

  $Packages = Get-Content $PackagesPath | Where-Object { $_.Trim() -and -not $_.Trim().StartsWith("#") }
  $VenvPython = Join-Path $VenvDir "Scripts\python.exe"
  $VenvTexsys = Join-Path $VenvDir "Scripts\texsys.exe"

  Push-Location $StageDir
  try {
    & uv pip install --python $VenvPython --find-links $WheelsDir --constraints $ConstraintsPath --no-sources --reinstall @Packages
    if ($LASTEXITCODE -ne 0) {
      throw "uv pip install 失败，退出码：$LASTEXITCODE"
    }
  } finally {
    Pop-Location
  }

  "@echo off`r`n`"$VenvTexsys`" %*`r`n" | Set-Content -Path $ShimPath -Encoding ASCII

  $InstalledVer = & $VenvTexsys --version
  Write-Host "安装完成：$InstalledVer"
  Write-Host "命令入口：$ShimPath"

  $PathEntries = ($env:PATH -split ";")
  if ($PathEntries -notcontains $BinDir) {
    Write-Host ""
    Write-Host "提示：请将 $BinDir 加入用户环境变量 PATH，然后新开终端运行 texsys。"
  }
} finally {
  if (Test-Path $WorkDir) {
    Remove-Item -Recurse -Force $WorkDir -ErrorAction SilentlyContinue
  }
}
