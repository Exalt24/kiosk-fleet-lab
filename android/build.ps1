# LIFESPAN: permanent
# Builds the APK without Gradle (aapt2, javac, d8, zipalign, apksigner), the same way as the other no-Gradle apps here.
# Usage: .\build.ps1 [-VersionCode 1] [-VersionName 0.1.0]    Output: build\kiosk-fleet.apk (debug signed)
param([int]$VersionCode = 1, [string]$VersionName = '0.1.0')
$ErrorActionPreference = 'Continue'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$sdk = if ($env:ANDROID_SDK_ROOT) { $env:ANDROID_SDK_ROOT } else { 'C:\Android\sdk' }
$bt = Join-Path $sdk 'build-tools\35.0.0'; $aj = Join-Path $sdk 'platforms\android-36\android.jar'
if (-not $env:JAVA_HOME) { $env:JAVA_HOME = 'C:\Program Files\Microsoft\jdk-21.0.12.8-hotspot' }
$env:PATH = "$env:JAVA_HOME\bin;$env:PATH"
$out = Join-Path $here 'build'
if (Test-Path $out) { Remove-Item $out -Recurse -Force }
New-Item -ItemType Directory -Path "$out\classes" | Out-Null
$src = Get-ChildItem (Join-Path $here 'src') -Recurse -Filter *.java | Where-Object { $_.Name -ne 'ScheduleTest.java' } | ForEach-Object FullName
& "$bt\aapt2.exe" compile --dir (Join-Path $here 'res') -o "$out\res.zip"; if ($LASTEXITCODE) { throw 'aapt2 compile failed' }
& "$bt\aapt2.exe" link -o "$out\base.apk" -I $aj --manifest (Join-Path $here 'AndroidManifest.xml') --min-sdk-version 28 --target-sdk-version 36 --version-code $VersionCode --version-name $VersionName "$out\res.zip"; if ($LASTEXITCODE) { throw 'aapt2 link failed' }
& javac -encoding UTF-8 -cp $aj --release 17 -Xlint:-options -d "$out\classes" $src; if ($LASTEXITCODE) { throw 'javac failed' }
& jar cf "$out\classes.jar" -C "$out\classes" .; if ($LASTEXITCODE) { throw 'jar failed' }
& "$bt\d8.bat" --min-api 28 --lib $aj --output $out "$out\classes.jar"; if ($LASTEXITCODE) { throw 'd8 failed' }
python -I -c "import zipfile,sys; z=zipfile.ZipFile(sys.argv[1],'a',zipfile.ZIP_DEFLATED); z.write(sys.argv[2],'classes.dex'); z.close()" "$out\base.apk" "$out\classes.dex"; if ($LASTEXITCODE) { throw 'zip failed' }
& "$bt\zipalign.exe" -f -p 4 "$out\base.apk" "$out\aligned.apk"; if ($LASTEXITCODE) { throw 'zipalign failed' }
$ks = Join-Path $here 'debug.keystore'
if (-not (Test-Path $ks)) { & keytool -genkeypair -keystore $ks -storepass android -keypass android -alias debug -keyalg RSA -keysize 2048 -validity 10000 -dname 'CN=kiosk-fleet-lab debug' | Out-Null }
& "$bt\apksigner.bat" sign --ks $ks --ks-pass pass:android --key-pass pass:android --out "$out\kiosk-fleet.apk" "$out\aligned.apk"; if ($LASTEXITCODE) { throw 'apksigner failed' }
Write-Host "built $out\kiosk-fleet.apk ($VersionName, code $VersionCode)"
