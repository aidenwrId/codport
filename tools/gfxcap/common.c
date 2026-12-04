#include "common.h"

#include <shlobj.h>
#include <stdarg.h>

static char g_game[16] = "unknown";
static char g_game_dir[MAX_PATH];
static char g_capture_dir[MAX_PATH];
static FILE *g_draws;
static FILE *g_blobs;
static gfxcap_map g_blob_seen;
static gfxcap_map g_shader_seen;
static BOOL g_textures;

HMODULE gfxcap_load_real(const wchar_t *dll)
{
	wchar_t path[MAX_PATH];
	UINT n = GetSystemDirectoryW(path, MAX_PATH);
	if (n == 0 || n + wcslen(dll) + 2 >= MAX_PATH)
		return NULL;
	wcscat_s(path, MAX_PATH, L"\\");
	wcscat_s(path, MAX_PATH, dll);
	return LoadLibraryW(path);
}

BOOL gfxcap_active_process(void)
{
	char path[MAX_PATH];
	const char *name;
	if (GetEnvironmentVariableA("GFXCAP_FORCE", path, MAX_PATH))   /* the offline self-test */
		return TRUE;
	GetModuleFileNameA(NULL, path, MAX_PATH);
	name = strrchr(path, '\\');
	name = name ? name + 1 : path;
	return _stricmp(name, "plutonium-bootstrapper-win32.exe") == 0 || _stricmp(name, "BlackOps.exe") == 0
		|| _stricmp(name, "t6zm.exe") == 0 || _stricmp(name, "t6mp.exe") == 0 || _stricmp(name, "t6zmv41.exe") == 0;
}

static void base_dir(char *out)
{
	char local[MAX_PATH];
	if (!SHGetSpecialFolderPathA(NULL, local, CSIDL_LOCAL_APPDATA, TRUE))
		strcpy_s(local, MAX_PATH, ".");
	sprintf_s(out, MAX_PATH, "%s\\codport", local);
	CreateDirectoryA(out, NULL);
	strcat_s(out, MAX_PATH, "\\gfxcap");
	CreateDirectoryA(out, NULL);
}

void gfxcap_set_game(const char *game)
{
	char dir[MAX_PATH];
	strcpy_s(g_game, sizeof(g_game), game);
	base_dir(dir);
	sprintf_s(g_game_dir, MAX_PATH, "%s\\%s", dir, g_game);
	CreateDirectoryA(g_game_dir, NULL);
	sprintf_s(dir, MAX_PATH, "%s\\shaders", g_game_dir);
	CreateDirectoryA(dir, NULL);
}

const char *gfxcap_game_dir(void) { return g_game_dir; }
const char *gfxcap_capture_dir(void) { return g_capture_dir; }
FILE *gfxcap_draws(void) { return g_draws; }

void gfxcap_log(const char *fmt, ...)
{
	char dir[MAX_PATH], path[MAX_PATH];
	FILE *f;
	va_list args;
	SYSTEMTIME t;
	base_dir(dir);
	sprintf_s(path, MAX_PATH, "%s\\gfxcap.log", dir);
	if (fopen_s(&f, path, "a") != 0 || !f)
		return;
	GetLocalTime(&t);
	fprintf(f, "%02d:%02d:%02d [%lu %s] ", t.wHour, t.wMinute, t.wSecond, GetCurrentProcessId(), g_game);
	va_start(args, fmt);
	vfprintf(f, fmt, args);
	va_end(args);
	fputc('\n', f);
	fclose(f);
}

uint64_t gfxcap_hash(const void *data, size_t size)
{
	const unsigned char *p = (const unsigned char *)data;
	uint64_t h = 14695981039346656037ULL;
	size_t i;
	for (i = 0; i < size; i++) {
		h ^= p[i];
		h *= 1099511628211ULL;
	}
	return h;
}

static size_t slot(uintptr_t key, size_t cap)
{
	uint64_t h = (uint64_t)key * 0x9E3779B97F4A7C15ULL;
	return (size_t)(h >> 20) & (cap - 1);
}

BOOL gfxcap_map_get(gfxcap_map *m, uintptr_t key, uint64_t *value)
{
	size_t i;
	if (!m->cap || !key)
		return FALSE;
	for (i = slot(key, m->cap); m->keys[i]; i = (i + 1) & (m->cap - 1)) {
		if (m->keys[i] == key) {
			if (value)
				*value = m->values[i];
			return TRUE;
		}
	}
	return FALSE;
}

void gfxcap_map_put(gfxcap_map *m, uintptr_t key, uint64_t value)
{
	size_t i;
	if (!key)
		return;
	if ((m->count + 1) * 2 > m->cap) {
		gfxcap_map grown;
		size_t j;
		grown.cap = m->cap ? m->cap * 2 : 4096;
		grown.count = 0;
		grown.keys = (uintptr_t *)calloc(grown.cap, sizeof(uintptr_t));
		grown.values = (uint64_t *)calloc(grown.cap, sizeof(uint64_t));
		for (j = 0; j < m->cap; j++)
			if (m->keys[j])
				gfxcap_map_put(&grown, m->keys[j], m->values[j]);
		free(m->keys);
		free(m->values);
		*m = grown;
	}
	for (i = slot(key, m->cap); m->keys[i]; i = (i + 1) & (m->cap - 1)) {
		if (m->keys[i] == key) {
			m->values[i] = value;
			return;
		}
	}
	m->keys[i] = key;
	m->values[i] = value;
	m->count++;
}

void gfxcap_map_clear(gfxcap_map *m)
{
	free(m->keys);
	free(m->values);
	memset(m, 0, sizeof(*m));
}

BOOL gfxcap_begin_capture(void)
{
	char path[MAX_PATH];
	SYSTEMTIME t;
	GetLocalTime(&t);
	sprintf_s(g_capture_dir, MAX_PATH, "%s\\%04d%02d%02d-%02d%02d%02d", g_game_dir, t.wYear, t.wMonth, t.wDay,
		t.wHour, t.wMinute, t.wSecond);
	if (!CreateDirectoryA(g_capture_dir, NULL) && GetLastError() != ERROR_ALREADY_EXISTS)
		return FALSE;
	sprintf_s(path, MAX_PATH, "%s\\passes", g_capture_dir);
	CreateDirectoryA(path, NULL);
	sprintf_s(path, MAX_PATH, "%s\\textures", g_capture_dir);
	CreateDirectoryA(path, NULL);
	sprintf_s(path, MAX_PATH, "%s\\draws.jsonl", g_capture_dir);
	if (fopen_s(&g_draws, path, "w") != 0)
		return FALSE;
	sprintf_s(path, MAX_PATH, "%s\\blobs.bin", g_capture_dir);
	if (fopen_s(&g_blobs, path, "wb") != 0) {
		fclose(g_draws);
		g_draws = NULL;
		return FALSE;
	}
	gfxcap_map_clear(&g_blob_seen);
	gfxcap_log("capture started: %s", g_capture_dir);
	return TRUE;
}

void gfxcap_end_capture(void)
{
	if (g_draws)
		fclose(g_draws);
	if (g_blobs)
		fclose(g_blobs);
	g_draws = NULL;
	g_blobs = NULL;
	gfxcap_log("capture finished: %s", g_capture_dir);
	MessageBeep(MB_ICONASTERISK);
}

/* blobs.bin: [u64 hash][u32 size][bytes] per unique blob. */
uint64_t gfxcap_blob(const void *data, size_t size)
{
	uint64_t h = gfxcap_hash(data, size) ^ (uint64_t)size;
	uint32_t n = (uint32_t)size;
	if (!h)
		h = 1;
	if (!g_blobs || gfxcap_map_get(&g_blob_seen, (uintptr_t)(h ^ (h >> 32)) | 1, NULL))
		return h;
	gfxcap_map_put(&g_blob_seen, (uintptr_t)(h ^ (h >> 32)) | 1, h);
	fwrite(&h, 8, 1, g_blobs);
	fwrite(&n, 4, 1, g_blobs);
	fwrite(data, 1, size, g_blobs);
	return h;
}

uint64_t gfxcap_save_shader(const void *code, size_t size)
{
	uint64_t h = gfxcap_hash(code, size);
	char path[MAX_PATH];
	FILE *f;
	uintptr_t key = (uintptr_t)(h ^ (h >> 32)) | 1;
	if (gfxcap_map_get(&g_shader_seen, key, NULL))
		return h;
	gfxcap_map_put(&g_shader_seen, key, h);
	sprintf_s(path, MAX_PATH, "%s\\shaders\\%016llx.bin", g_game_dir, (unsigned long long)h);
	if (GetFileAttributesA(path) != INVALID_FILE_ATTRIBUTES)
		return h;
	if (fopen_s(&f, path, "wb") == 0 && f) {
		fwrite(code, 1, size, f);
		fclose(f);
	}
	return h;
}

#pragma pack(push, 1)
typedef struct {
	DWORD magic, size, flags, height, width, pitch, depth, mips, reserved1[11];
	DWORD pf_size, pf_flags, pf_fourcc, pf_bits, pf_r, pf_g, pf_b, pf_a;
	DWORD caps, caps2, caps3, caps4, reserved2;
	DWORD dxgi_format, dimension, misc, array_size, misc2;
} dds_dx10;
#pragma pack(pop)

BOOL gfxcap_write_dds(const char *path, UINT dxgi_format, UINT width, UINT height, UINT mips, UINT array_size,
                      BOOL cube, const gfxcap_sub *subs, UINT sub_count)
{
	dds_dx10 h;
	FILE *f;
	UINT i, r;
	memset(&h, 0, sizeof(h));
	h.magic = 0x20534444;
	h.size = 124;
	h.flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x20000;
	h.height = height;
	h.width = width;
	h.mips = mips;
	h.pf_size = 32;
	h.pf_flags = 0x4;
	h.pf_fourcc = 0x30315844; /* "DX10" */
	h.caps = 0x1000 | (mips > 1 ? 0x400008 : 0);
	h.dxgi_format = dxgi_format;
	h.dimension = 3; /* texture2d */
	h.misc = cube ? 0x4 : 0;
	h.array_size = cube ? array_size / 6 : array_size;
	if (fopen_s(&f, path, "wb") != 0 || !f)
		return FALSE;
	fwrite(&h, sizeof(h), 1, f);
	for (i = 0; i < sub_count; i++)
		for (r = 0; r < subs[i].rows; r++)
			fwrite((const char *)subs[i].data + (size_t)r * subs[i].pitch, 1, subs[i].pitch, f);
	fclose(f);
	return TRUE;
}

static BOOL g_down, g_down_tex;

BOOL gfxcap_hotkey(void)
{
	static int frame;
	char auto_frame[16];
	BOOL down = (GetAsyncKeyState(VK_F11) & 0x8000) != 0;
	BOOL down_tex = (GetAsyncKeyState(VK_F10) & 0x8000) != 0;
	BOOL fire = FALSE;
	/* The offline self-test: GFXCAP_AUTO=<frame> captures that frame, with textures. */
	if (GetEnvironmentVariableA("GFXCAP_AUTO", auto_frame, sizeof(auto_frame)) && ++frame == atoi(auto_frame)) {
		g_textures = TRUE;
		return TRUE;
	}
	if (down && !g_down) {
		fire = TRUE;
		g_textures = FALSE;
	}
	if (down_tex && !g_down_tex) {
		fire = TRUE;
		g_textures = TRUE;
	}
	g_down = down;
	g_down_tex = down_tex;
	return fire;
}

BOOL gfxcap_want_textures(void) { return g_textures; }
