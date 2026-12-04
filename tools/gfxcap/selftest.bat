@echo off
rem Build the proxies, then run both self-tests against them (a forced capture of frame 2).
setlocal
cd /d "%~dp0"
call "%~dp0build.bat" || exit /b 1
cd /d "%~dp0"
call "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvarsall.bat" x86 >nul
cl /nologo /W3 /Foobj\ test_d3d9.c /Fe:obj\test_d3d9.exe /link d3dcompiler.lib user32.lib || exit /b 1
cl /nologo /W3 /Foobj\ test_d3d11.c /Fe:obj\test_d3d11.exe /link d3dcompiler.lib user32.lib dxguid.lib || exit /b 1
set GFXCAP_FORCE=1
set GFXCAP_AUTO=2
obj\test_d3d9.exe "%~dp0bin\d3d9.dll" || exit /b 1
obj\test_d3d11.exe "%~dp0bin\d3d11.dll" || exit /b 1
echo selftest ran
