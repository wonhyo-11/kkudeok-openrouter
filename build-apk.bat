@echo off
setlocal
chcp 65001 >nul
rem Kkudeok Android build. Supports paths with spaces/Korean via %~dp0.
rem   build-apk.bat          : unit tests + debug APK only (default)
rem   build-apk.bat install  : also install, ONLY if exactly one authorized device is connected
set "ROOT=%~dp0"
if "%JAVA_HOME%"=="" set "JAVA_HOME=C:\Program Files\Android\Android Studio\jbr"
if "%ANDROID_HOME%"=="" set "ANDROID_HOME=%LOCALAPPDATA%\Android\Sdk"
pushd "%ROOT%android-app"
call "%ROOT%android-app\gradlew.bat" testDebugUnitTest assembleDebug --console=plain
if errorlevel 1 (
  popd
  echo [error] build failed.
  exit /b 1
)
set "APK=%ROOT%android-app\app\build\outputs\apk\debug\app-debug.apk"
for %%A in ("%APK%") do echo APK: %%~fA  [%%~zA bytes]
if /i not "%~1"=="install" (
  popd
  exit /b 0
)
set "ADB=%ANDROID_HOME%\platform-tools\adb.exe"
set /a N=0
for /f "skip=1 tokens=1,2" %%a in ('call "%ADB%" devices') do if "%%b"=="device" set /a N+=1
if not "%N%"=="1" (
  echo [skip] install needs exactly one authorized device. authorized devices: %N%
  popd
  exit /b 2
)
"%ADB%" install -r "%APK%"
set "RC=%errorlevel%"
popd
exit /b %RC%
