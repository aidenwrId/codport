/*
 * gfxcap: frame capture for Black Ops (d3d9) and Black Ops II (d3d11), to compare the two games' draws
 * pass by pass (tools/diagnostics/gfxcap_compare.py). Shared helpers.
 */
#pragma once

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

/* The real system DLL, loaded from the system directory at attach. */
HMODULE gfxcap_load_real(const wchar_t *dll);
void gfxcap_resolve_exports(HMODULE real);

/* Whether this process is one gfxcap captures in (the Plutonium bootstrapper or the games themselves). */
BOOL gfxcap_active_process(void);

void gfxcap_log(const char *fmt, ...);

uint64_t gfxcap_hash(const void *data, size_t size);

/* Pointer -> 64-bit value map (shader and resource identities). */
typedef struct { uintptr_t *keys; uint64_t *values; size_t cap, count; } gfxcap_map;
BOOL gfxcap_map_get(gfxcap_map *m, uintptr_t key, uint64_t *value);
void gfxcap_map_put(gfxcap_map *m, uintptr_t key, uint64_t value);
void gfxcap_map_clear(gfxcap_map *m);

/* %LOCALAPPDATA%\codport\gfxcap\<game>\ (created). */
const char *gfxcap_game_dir(void);
void gfxcap_set_game(const char *game);

/* Starts a capture folder: <game dir>\<timestamp>\ with passes\ and textures\ inside. */
BOOL gfxcap_begin_capture(void);
const char *gfxcap_capture_dir(void);
FILE *gfxcap_draws(void);        /* draws.jsonl */
void gfxcap_end_capture(void);

/* Blobs (constant snapshots) deduplicated by content: returns the blob's id (its hash). */
uint64_t gfxcap_blob(const void *data, size_t size);

/* Saves shader bytecode once into <game dir>\shaders\<hash>.bin; returns the hash. */
uint64_t gfxcap_save_shader(const void *code, size_t size);

/* A DDS with the DX10 header (any DXGI format); rows of `pitch` bytes, `rows` per subresource. */
typedef struct { const void *data; UINT pitch; UINT rows; } gfxcap_sub;
BOOL gfxcap_write_dds(const char *path, UINT dxgi_format, UINT width, UINT height, UINT mips, UINT array_size,
                      BOOL cube, const gfxcap_sub *subs, UINT sub_count);

/* The capture hotkey (F11): TRUE once per press. */
BOOL gfxcap_hotkey(void);
/* F10: capture textures too. */
BOOL gfxcap_want_textures(void);
