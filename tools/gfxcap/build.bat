@echo off
rem Build gfxcap (32-bit: both games are x86). Output in tools\gfxcap\bin:
rem   gfxcap_t5.dll, gfxcap_t6.dll  injected into a running game (lan_capture.py) -- what the games use
rem   d3d9.dll, d3d11.dll           proxies (the offline self-test; Plutonium T5 hangs with a proxy in front of it)
rem   inject.exe
setlocal
cd /d "%~dp0"
call "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvarsall.bat" x86 >nul || exit /b 1
cd /d "%~dp0"
python gen_exports.py || exit /b 1
if not exist bin mkdir bin
if not exist obj mkdir obj
set CFLAGS=/nologo /O2 /W3 /MT /GS- /D_CRT_SECURE_NO_WARNINGS /Foobj\
set LIBS=user32.lib shell32.lib
cl %CFLAGS% /LD cap_d3d9.c common.c exports_d3d9.c /Fe:bin\d3d9.dll /link /DEF:exports_d3d9.def %LIBS% /SAFESEH:NO || exit /b 1
cl %CFLAGS% /LD cap_d3d11.c common.c exports_d3d11.c /Fe:bin\d3d11.dll /link /DEF:exports_d3d11.def %LIBS% dxguid.lib /SAFESEH:NO || exit /b 1
cl %CFLAGS% /DGFXCAP_INJECT /LD cap_d3d9.c common.c /Fe:bin\gfxcap_t5.dll /link %LIBS% /SAFESEH:NO || exit /b 1
cl %CFLAGS% /DGFXCAP_INJECT /LD cap_d3d11.c common.c /Fe:bin\gfxcap_t6.dll /link %LIBS% dxguid.lib /SAFESEH:NO || exit /b 1
cl %CFLAGS% inject.c /Fe:bin\inject.exe /link || exit /b 1
echo built
