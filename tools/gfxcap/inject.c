/* Load a DLL into a running 32-bit process: inject.exe <pid> <dll path>. Exit code 0 when it loaded. */
#include <windows.h>
#include <stdio.h>
#include <wchar.h>

int wmain(int argc, wchar_t **argv)
{
	DWORD pid, code = 0;
	HANDLE proc, thread;
	void *remote;
	SIZE_T size;
	FARPROC load;
	if (argc != 3) {
		fwprintf(stderr, L"usage: inject <pid> <dll>\n");
		return 2;
	}
	pid = (DWORD)_wtoi(argv[1]);
	size = (wcslen(argv[2]) + 1) * sizeof(wchar_t);
	proc = OpenProcess(PROCESS_CREATE_THREAD | PROCESS_QUERY_INFORMATION | PROCESS_VM_OPERATION | PROCESS_VM_WRITE
		| PROCESS_VM_READ, FALSE, pid);
	if (!proc) {
		fwprintf(stderr, L"OpenProcess failed: %lu\n", GetLastError());
		return 1;
	}
	remote = VirtualAllocEx(proc, NULL, size, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
	if (!remote || !WriteProcessMemory(proc, remote, argv[2], size, NULL)) {
		fwprintf(stderr, L"writing the path failed: %lu\n", GetLastError());
		return 1;
	}
	/* kernel32 sits at the same address in every 32-bit process of the session. */
	load = GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "LoadLibraryW");
	thread = CreateRemoteThread(proc, NULL, 0, (LPTHREAD_START_ROUTINE)load, remote, 0, NULL);
	if (!thread) {
		fwprintf(stderr, L"CreateRemoteThread failed: %lu\n", GetLastError());
		return 1;
	}
	WaitForSingleObject(thread, 30000);
	GetExitCodeThread(thread, &code);
	VirtualFreeEx(proc, remote, 0, MEM_RELEASE);
	CloseHandle(thread);
	CloseHandle(proc);
	if (!code) {
		fwprintf(stderr, L"LoadLibrary in the game returned NULL\n");
		return 1;
	}
	wprintf(L"loaded at %08lx\n", code);
	return 0;
}
