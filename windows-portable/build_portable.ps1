# build_portable.ps1
# Chạy file này TRÊN MÁY WINDOWS có internet để build bản portable v1.0.
# Output: windows-portable\dist\TraCuuHoaDon-v1.0-portable.zip
#
# Cách chạy: double-click build.bat trong cùng thư mục (đơn giản nhất),
# hoặc mở PowerShell trong thư mục windows-portable\, gõ:
#   powershell -ExecutionPolicy Bypass -File build_portable.ps1

$ErrorActionPreference = "Stop"

$PyVersion   = "3.10.11"
$AppName     = "TraCuuHoaDon"
$ScriptDir   = $PSScriptRoot
$RootDir     = Split-Path -Parent $ScriptDir
$DistRoot    = Join-Path $ScriptDir "dist"
$DistDir     = Join-Path $DistRoot $AppName
$RuntimeDir  = Join-Path $DistDir "runtime"
$AppDir      = Join-Path $DistDir "app"

Write-Host "=== 1/7: Don dep build cu ===" -ForegroundColor Cyan
Remove-Item -Recurse -Force $DistDir -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $RuntimeDir | Out-Null
New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
$SystemDir   = Join-Path $DistDir "system"
New-Item -ItemType Directory -Force -Path $SystemDir | Out-Null

Write-Host "=== 2/7: Tai Python $PyVersion embeddable ===" -ForegroundColor Cyan
$PyZipUrl  = "https://www.python.org/ftp/python/$PyVersion/python-$PyVersion-embed-amd64.zip"
$PyZipPath = Join-Path $env:TEMP "python-embed-$PyVersion.zip"
if (-not (Test-Path $PyZipPath)) {
    Invoke-WebRequest -Uri $PyZipUrl -OutFile $PyZipPath
}
Expand-Archive -Path $PyZipPath -DestinationPath $RuntimeDir -Force

Write-Host "=== 3/7: Bat site-packages cho embeddable Python ===" -ForegroundColor Cyan
$PthFile = Get-ChildItem $RuntimeDir -Filter "python*._pth" | Select-Object -First 1
$pthContent = Get-Content $PthFile.FullName
$pthContent = $pthContent -replace '^#import site', 'import site'
Set-Content $PthFile.FullName $pthContent
Add-Content $PthFile.FullName "Lib\site-packages"

Write-Host "=== 4/7: Cai pip vao embeddable Python ===" -ForegroundColor Cyan
$GetPipPath = Join-Path $env:TEMP "get-pip.py"
if (-not (Test-Path $GetPipPath)) {
    Invoke-WebRequest -Uri "https://bootstrap.pypa.io/get-pip.py" -OutFile $GetPipPath
}
& "$RuntimeDir\python.exe" $GetPipPath --no-warn-script-location

Write-Host "=== 5/7: Cai dependencies (requirements.txt) ===" -ForegroundColor Cyan
& "$RuntimeDir\python.exe" -m pip install --no-warn-script-location -r (Join-Path $RootDir "requirements.txt")
Write-Host "    (Bo qua 'playwright install chromium' - dung Google Chrome co san tren may, channel=chrome)" -ForegroundColor Yellow

Write-Host "=== 6/7: Copy source code ===" -ForegroundColor Cyan
$FilesToCopy = @(
    "server.py", "runner.py", "login.py", "config.py", "captcha.py",
    "api_search.py", "excel_export.py", "pdf_export.py",
    "invoice_template.xlsx", "requirements.txt"
)
foreach ($f in $FilesToCopy) {
    $src = Join-Path $RootDir $f
    if (Test-Path $src) {
        Copy-Item $src -Destination $AppDir
    } else {
        Write-Warning "Khong tim thay $f, bo qua."
    }
}
Copy-Item (Join-Path $RootDir "templates") -Destination $AppDir -Recurse
if (Test-Path (Join-Path $RootDir "invoice_assets")) {
    Copy-Item (Join-Path $RootDir "invoice_assets") -Destination $AppDir -Recurse
}
New-Item -ItemType Directory -Force -Path (Join-Path $AppDir "output") | Out-Null

# .env cho bản portable: HEADLESS=true, BROWSER_CHANNEL=chrome (dung Chrome co san)
# Dung ASCII (khong dau) + ghi thang qua .NET de tranh Windows PowerShell 5.1
# tu them BOM vao dau file UTF8 (Set-Content -Encoding UTF8 bi loi nay), khien
# python-dotenv doc sai key dau tien (LOGIN_URL bi rong -> loi "navigating to ''").
$envContent = @(
    "LOGIN_URL=https://hoadondientu.gdt.gov.vn",
    "OUTPUT_DIR=output",
    "HEADLESS=true",
    "SLOW_MO=100",
    "BROWSER_CHANNEL=chrome"
) -join "`r`n"
[System.IO.File]::WriteAllText((Join-Path $AppDir ".env"), $envContent, [System.Text.Encoding]::ASCII)

Copy-Item (Join-Path $ScriptDir "templates\README_USER.txt") -Destination $DistDir
Copy-Item (Join-Path $ScriptDir "templates\updater.py") -Destination $SystemDir
Copy-Item (Join-Path $ScriptDir "templates\update.ini") -Destination $SystemDir
Copy-Item (Join-Path $ScriptDir "templates\launcher.py") -Destination $SystemDir
Copy-Item (Join-Path $ScriptDir "templates\TraCuuHoaDon.vbs") -Destination $DistDir

# Repo public: update.ini giu token trong — KHONG nhung token vao goi phat hanh.

# Ghi SHA commit hien tai vao update_state.json (de updater biet dang o ban nao).
# Khong co git thi bo qua — lan chay dau updater se hoi update 1 lan, vo hai.
try {
    $sha = (git -C $RootDir rev-parse HEAD 2>$null).Trim()
    if ($sha) {
        Set-Content (Join-Path $SystemDir "update_state.json") ('{"sha": "' + $sha + '"}')
    }
} catch { }

Write-Host "=== 7/7: Dong goi ZIP ===" -ForegroundColor Cyan
$ZipPath = Join-Path $DistRoot "$AppName-v2.9-portable.zip"
Remove-Item $ZipPath -ErrorAction SilentlyContinue
# make_zip.py bo cac phan thu vien app khong dung (goi nhe hon ~60 MB)
& (Join-Path $DistDir "runtime\python.exe") -B (Join-Path $PSScriptRoot "make_zip.py") $DistDir $ZipPath
if ($LASTEXITCODE -ne 0) { throw "Dong goi ZIP that bai" }

Write-Host ""
Write-Host "HOAN TAT! File portable: $ZipPath" -ForegroundColor Green
Write-Host "Gui file ZIP nay cho user, huong dan giai nen va chay TraCuuHoaDon.vbs (xem README_USER.txt)." -ForegroundColor Green
