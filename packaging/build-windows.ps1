$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
python -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) { throw "Las pruebas fallaron." }
python -m pip install "pyinstaller>=6,<7"
if ($LASTEXITCODE -ne 0) { throw "No se pudo instalar PyInstaller." }
python -m PyInstaller --clean --noconfirm --onefile --windowed --name AudREd --version-file packaging/windows-version.txt --icon assets/audred.ico --add-data 'assets/audred.ico:assets' run.py
if ($LASTEXITCODE -ne 0) { throw "No se pudo compilar AudREd." }
$exe = Join-Path $PWD "dist\AudREd.exe"
if (-not (Test-Path $exe)) { throw "No se genero el ejecutable." }
$info = (Get-Item $exe).VersionInfo
if ($info.CompanyName -ne "Nah086" -or $info.ProductVersion -ne "1.0.1") { throw "No se incorporaron los metadatos del autor." }
$reportDir = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { $env:TEMP }
$report = Join-Path $reportDir "audred-selftest.txt"
$process = Start-Process -FilePath $exe -ArgumentList "--self-test --report `"$report`"" -PassThru -Wait
if (Test-Path $report) { Get-Content $report }
if ($process.ExitCode -ne 0 -or -not (Test-Path $report) -or (Get-Content $report -Raw) -notmatch "^PASS:") { throw "Prueba del ejecutable fallida." }
$bundle = Join-Path $PWD "dist\AudREd-portable"
New-Item -ItemType Directory -Path $bundle -Force | Out-Null
Copy-Item $exe (Join-Path $bundle "AudREd.exe")
Copy-Item README.md (Join-Path $bundle "LEEME.md")
python -c "import sys,pathlib,shutil; p=pathlib.Path(sys.base_prefix)/'LICENSE.txt'; shutil.copy2(p, r'dist\AudREd-portable\Python-LICENSE.txt') if p.exists() else None"
$archive = Join-Path $PWD "dist\AudREd-Windows-x64.zip"
Compress-Archive -Path $bundle -DestinationPath $archive -Force
@($exe, $archive) | ForEach-Object { $h=Get-FileHash -Path $_ -Algorithm SHA256; "$($h.Hash)  $(Split-Path $_ -Leaf)" } | Set-Content -Encoding ascii "dist\SHA256SUMS.txt"
Write-Host "Paquete compilado y validado: $archive"
