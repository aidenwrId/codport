/*
 * gfxcap for Black Ops (Direct3D 9). A d3d9.dll proxy: every export forwards to the system DLL, and the
 * device's methods are patched in its vtable (CINTERFACE: by name, not by index) to shadow what a draw
 * reads -- shaders, float constants, textures, render and sampler states, the render target -- and, for
 * one frame after F11 (F10: with textures), to write every draw to draws.jsonl and every finished render
 * target (a pass) to passes\NNNN.dds.
 */
#define CINTERFACE
#define COBJMACROS
#include "common.h"

#include <d3d9.h>

#define MAX_EVENT_DEPTH 32
#define VS_REGS 256
#define PS_REGS 224
#define SAMPLERS 20

static HMODULE g_real_dll;
static BOOL g_active;

static IDirect3D9 *(WINAPI *real_Direct3DCreate9)(UINT);
static HRESULT (WINAPI *real_Direct3DCreate9Ex)(UINT, IDirect3D9Ex **);
static int (WINAPI *real_BeginEvent)(D3DCOLOR, LPCWSTR);
static int (WINAPI *real_EndEvent)(void);
static void (WINAPI *real_SetMarker)(D3DCOLOR, LPCWSTR);

typedef HRESULT (WINAPI *save_surface_fn)(LPCSTR, int, IDirect3DSurface9 *, const PALETTEENTRY *, const RECT *);
typedef HRESULT (WINAPI *save_texture_fn)(LPCSTR, int, IDirect3DBaseTexture9 *, const PALETTEENTRY *);
static save_surface_fn d3dx_save_surface;
static save_texture_fn d3dx_save_texture;
#define D3DXIFF_PNG 3
#define D3DXIFF_DDS 4

/* ---- shadowed state ------------------------------------------------------------------------------ */
static float g_vsc[VS_REGS][4], g_psc[PS_REGS][4];
static unsigned g_vs_version = 1, g_ps_version = 1, g_rs_version = 1, g_ss_version = 1;
static unsigned g_vs_dumped, g_ps_dumped, g_rs_dumped, g_ss_dumped;
static uint64_t g_vs_blob, g_ps_blob, g_rs_blob, g_ss_blob;
static DWORD g_rs[256];
static DWORD g_ss[SAMPLERS][14];
static IDirect3DBaseTexture9 *g_tex[SAMPLERS];
static IDirect3DVertexShader9 *g_vs;
static IDirect3DPixelShader9 *g_ps;
static IDirect3DSurface9 *g_rt;
static IDirect3DVertexBuffer9 *g_vb;
static UINT g_vb_offset, g_vb_stride;
static IDirect3DVertexDeclaration9 *g_decl;

static wchar_t g_events[MAX_EVENT_DEPTH][96];
static int g_event_depth;

/* ---- capture state ------------------------------------------------------------------------------- */
static BOOL g_capturing, g_capture_next;
static unsigned g_draw_index, g_pass_index, g_draws_in_pass;
static gfxcap_map g_shader_hash;   /* shader object -> bytecode hash */
static gfxcap_map g_tex_dumped;

/* ---- the originals ------------------------------------------------------------------------------- */
static HRESULT (STDMETHODCALLTYPE *o_CreateDevice)(IDirect3D9 *, UINT, D3DDEVTYPE, HWND, DWORD,
	D3DPRESENT_PARAMETERS *, IDirect3DDevice9 **);

/* Direct3D 9 keeps one method table per device class (a pure device is its own class), shared by every
   device of it. Each class hooked keeps a copy of its own originals: a call goes back to its own class. */
#define MAX_CLASSES 8
static struct { IDirect3DDevice9Vtbl *vt; IDirect3DDevice9Vtbl orig; } g_dev_class[MAX_CLASSES];
static struct { IDirect3DSwapChain9Vtbl *vt; IDirect3DSwapChain9Vtbl orig; } g_sc_class[MAX_CLASSES];

static const IDirect3DDevice9Vtbl *ORIG(IDirect3DDevice9 *dev)
{
	int i;
	for (i = 0; i < MAX_CLASSES && g_dev_class[i].vt; i++)
		if (g_dev_class[i].vt == dev->lpVtbl)
			return &g_dev_class[i].orig;
	return &g_dev_class[0].orig;   /* unreachable: only hooked classes call the hooks */
}

static const IDirect3DSwapChain9Vtbl *SC_ORIG(IDirect3DSwapChain9 *sc)
{
	int i;
	for (i = 0; i < MAX_CLASSES && g_sc_class[i].vt; i++)
		if (g_sc_class[i].vt == sc->lpVtbl)
			return &g_sc_class[i].orig;
	return &g_sc_class[0].orig;
}

static int sampler_slot(DWORD sampler)
{
	if (sampler < 16)
		return (int)sampler;
	if (sampler >= D3DVERTEXTEXTURESAMPLER0 && sampler <= D3DVERTEXTEXTURESAMPLER3)
		return 16 + (int)(sampler - D3DVERTEXTEXTURESAMPLER0);
	return -1;
}

static void load_d3dx(void)
{
	HMODULE d3dx = LoadLibraryA("d3dx9_43.dll");
	if (!d3dx)
		return;
	d3dx_save_surface = (save_surface_fn)GetProcAddress(d3dx, "D3DXSaveSurfaceToFileA");
	d3dx_save_texture = (save_texture_fn)GetProcAddress(d3dx, "D3DXSaveTextureToFileA");
}

/* ---- dumping ------------------------------------------------------------------------------------- */

/* A render target (or any surface) to a file, through a system-memory copy. */
static BOOL save_surface(IDirect3DDevice9 *dev, IDirect3DSurface9 *surface, const char *path, int format)
{
	D3DSURFACE_DESC desc;
	IDirect3DSurface9 *resolved = NULL, *sys = NULL, *src = surface;
	HRESULT hr;
	BOOL ok = FALSE;
	if (!surface || !d3dx_save_surface || FAILED(IDirect3DSurface9_GetDesc(surface, &desc)))
		return FALSE;
	if (!(desc.Usage & D3DUSAGE_RENDERTARGET) && desc.Pool != D3DPOOL_DEFAULT)
		return SUCCEEDED(d3dx_save_surface(path, format, surface, NULL, NULL));
	if (desc.MultiSampleType != D3DMULTISAMPLE_NONE) {
		if (FAILED(IDirect3DDevice9_CreateRenderTarget(dev, desc.Width, desc.Height, desc.Format, D3DMULTISAMPLE_NONE,
				0, FALSE, &resolved, NULL)))
			return FALSE;
		IDirect3DDevice9_StretchRect(dev, surface, NULL, resolved, NULL, D3DTEXF_NONE);
		src = resolved;
	}
	hr = IDirect3DDevice9_CreateOffscreenPlainSurface(dev, desc.Width, desc.Height, desc.Format, D3DPOOL_SYSTEMMEM,
		&sys, NULL);
	if (SUCCEEDED(hr) && SUCCEEDED(IDirect3DDevice9_GetRenderTargetData(dev, src, sys)))
		ok = SUCCEEDED(d3dx_save_surface(path, format, sys, NULL, NULL));
	if (sys)
		IDirect3DSurface9_Release(sys);
	if (resolved)
		IDirect3DSurface9_Release(resolved);
	return ok;
}

static void dump_pass(IDirect3DDevice9 *dev, const char *why)
{
	char path[MAX_PATH], file[64];
	D3DSURFACE_DESC desc;
	FILE *f = gfxcap_draws();
	if (!g_capturing || !g_rt || !g_draws_in_pass)
		return;
	memset(&desc, 0, sizeof(desc));
	IDirect3DSurface9_GetDesc(g_rt, &desc);
	sprintf_s(file, sizeof(file), "passes\\%04u.dds", g_pass_index);
	sprintf_s(path, MAX_PATH, "%s\\%s", gfxcap_capture_dir(), file);
	save_surface(dev, g_rt, path, D3DXIFF_DDS);
	fprintf(f, "{\"pass\":%u,\"file\":\"passes/%04u.dds\",\"rt\":\"%p\",\"fmt\":%u,\"w\":%u,\"h\":%u,\"draws\":%u,\"why\":\"%s\"}\n",
		g_pass_index, g_pass_index, (void *)g_rt, (unsigned)desc.Format, desc.Width, desc.Height, g_draws_in_pass, why);
	g_pass_index++;
	g_draws_in_pass = 0;
}

static uint64_t shader_hash(void *shader, BOOL pixel)
{
	uint64_t h = 0;
	UINT size = 0;
	void *code;
	if (!shader)
		return 0;
	if (gfxcap_map_get(&g_shader_hash, (uintptr_t)shader, &h))
		return h;
	if (pixel)
		IDirect3DPixelShader9_GetFunction((IDirect3DPixelShader9 *)shader, NULL, &size);
	else
		IDirect3DVertexShader9_GetFunction((IDirect3DVertexShader9 *)shader, NULL, &size);
	if (!size)
		return 0;
	code = malloc(size);
	if (pixel)
		IDirect3DPixelShader9_GetFunction((IDirect3DPixelShader9 *)shader, code, &size);
	else
		IDirect3DVertexShader9_GetFunction((IDirect3DVertexShader9 *)shader, code, &size);
	h = gfxcap_save_shader(code, size);
	free(code);
	gfxcap_map_put(&g_shader_hash, (uintptr_t)shader, h);
	return h;
}

static void write_events(FILE *f)
{
	int i;
	fputs("\"ev\":\"", f);
	for (i = 0; i < g_event_depth; i++) {
		const wchar_t *c;
		if (i)
			fputc('/', f);
		for (c = g_events[i]; *c; c++)
			fputc((*c >= 32 && *c < 127 && *c != '"' && *c != '\\') ? (char)*c : '_', f);
	}
	fputs("\"", f);
}

static void write_texture(IDirect3DDevice9 *dev, FILE *f, int slot, IDirect3DBaseTexture9 *tex)
{
	D3DRESOURCETYPE type = IDirect3DBaseTexture9_GetType(tex);
	D3DSURFACE_DESC desc;
	D3DVOLUME_DESC vdesc;
	UINT levels = IDirect3DBaseTexture9_GetLevelCount(tex);
	UINT w = 0, h = 0, d = 1, fmt = 0, usage = 0, pool = 0;
	memset(&desc, 0, sizeof(desc));
	if (type == D3DRTYPE_TEXTURE && SUCCEEDED(IDirect3DTexture9_GetLevelDesc((IDirect3DTexture9 *)tex, 0, &desc))) {
		w = desc.Width; h = desc.Height; fmt = desc.Format; usage = desc.Usage; pool = desc.Pool;
	} else if (type == D3DRTYPE_CUBETEXTURE && SUCCEEDED(IDirect3DCubeTexture9_GetLevelDesc((IDirect3DCubeTexture9 *)tex, 0, &desc))) {
		w = desc.Width; h = desc.Height; fmt = desc.Format; usage = desc.Usage; pool = desc.Pool;
	} else if (type == D3DRTYPE_VOLUMETEXTURE && SUCCEEDED(IDirect3DVolumeTexture9_GetLevelDesc((IDirect3DVolumeTexture9 *)tex, 0, &vdesc))) {
		w = vdesc.Width; h = vdesc.Height; d = vdesc.Depth; fmt = vdesc.Format; usage = vdesc.Usage; pool = vdesc.Pool;
	}
	fprintf(f, "[%d,\"%p\",%u,%u,%u,%u,%u,%u,%u,%u]", slot, (void *)tex, (unsigned)type, fmt, w, h, d, levels, usage, pool);
	if (gfxcap_want_textures() && !gfxcap_map_get(&g_tex_dumped, (uintptr_t)tex, NULL)) {
		char path[MAX_PATH];
		gfxcap_map_put(&g_tex_dumped, (uintptr_t)tex, 1);
		sprintf_s(path, MAX_PATH, "%s\\textures\\%p.dds", gfxcap_capture_dir(), (void *)tex);
		if (usage & D3DUSAGE_RENDERTARGET) {
			if (type == D3DRTYPE_TEXTURE) {
				IDirect3DSurface9 *s = NULL;
				if (SUCCEEDED(IDirect3DTexture9_GetSurfaceLevel((IDirect3DTexture9 *)tex, 0, &s))) {
					save_surface(dev, s, path, D3DXIFF_DDS);
					IDirect3DSurface9_Release(s);
				}
			}
		} else if (d3dx_save_texture) {
			d3dx_save_texture(path, D3DXIFF_DDS, tex, NULL);
		}
	}
}

/* The vertices (and indices) an effect draw used, as cap_d3d11.c writes them: "verts":[blob, first vertex, stride] and
   "inds":[blob, 16|32]. Only user-pointer draws and dynamic vertex buffers -- effects, not the world. Lets a port's
   effect geometry (a line's width, its vertex colour) be compared with Black Ops' (2026-10-06: the lighthouse beam). */
static void write_vertices(IDirect3DDevice9 *dev, FILE *f, const char *call, UINT prim_type, INT base, UINT min_index,
                           UINT verts, UINT start, UINT count, const void *up, UINT up_stride, const void *up_idx,
                           D3DFORMAT up_fmt)
{
	UINT indices, first, last, isize;
	IDirect3DIndexBuffer9 *ib = NULL;
	void *locked = NULL;
	uint64_t ids = 0;
	switch (prim_type) {
	case D3DPT_TRIANGLELIST: indices = count * 3; break;
	case D3DPT_TRIANGLESTRIP: case D3DPT_TRIANGLEFAN: indices = count + 2; break;
	case D3DPT_LINELIST: indices = count * 2; break;
	case D3DPT_LINESTRIP: indices = count + 1; break;
	default: indices = count; break;
	}
	if (up) {
		if (up_idx) {
			isize = up_fmt == D3DFMT_INDEX32 ? 4 : 2;
			ids = gfxcap_blob(up_idx, indices * isize);
			fprintf(f, ",\"inds\":[\"%016llx\",%u]", (unsigned long long)ids, isize * 8);
			fprintf(f, ",\"verts\":[\"%016llx\",%u,%u]",
				(unsigned long long)gfxcap_blob((const char *)up + min_index * up_stride, verts * up_stride), min_index, up_stride);
		} else {
			fprintf(f, ",\"verts\":[\"%016llx\",0,%u]", (unsigned long long)gfxcap_blob(up, indices * up_stride), up_stride);
		}
		return;
	}
	if (!g_vb || !g_vb_stride)
		return;
	{
		D3DVERTEXBUFFER_DESC desc;
		if (FAILED(IDirect3DVertexBuffer9_GetDesc(g_vb, &desc)) || !(desc.Usage & D3DUSAGE_DYNAMIC))
			return;
	}
	if (strcmp(call, "DIP") == 0) {
		D3DINDEXBUFFER_DESC idesc;
		if (FAILED(ORIG(dev)->GetIndices(dev, &ib)) || !ib)
			return;
		IDirect3DIndexBuffer9_GetDesc(ib, &idesc);
		isize = idesc.Format == D3DFMT_INDEX32 ? 4 : 2;
		if (SUCCEEDED(IDirect3DIndexBuffer9_Lock(ib, start * isize, indices * isize, &locked, D3DLOCK_READONLY))) {
			ids = gfxcap_blob(locked, indices * isize);
			IDirect3DIndexBuffer9_Unlock(ib);
		}
		IDirect3DIndexBuffer9_Release(ib);
		fprintf(f, ",\"inds\":[\"%016llx\",%u]", (unsigned long long)ids, isize * 8);
		first = (UINT)(base + (INT)min_index);
		last = first + verts - 1;
	} else {
		first = start;
		last = start + indices - 1;
	}
	if (SUCCEEDED(IDirect3DVertexBuffer9_Lock(g_vb, g_vb_offset + first * g_vb_stride, (last - first + 1) * g_vb_stride,
	                                          &locked, D3DLOCK_READONLY))) {
		fprintf(f, ",\"verts\":[\"%016llx\",%u,%u]",
			(unsigned long long)gfxcap_blob(locked, (last - first + 1) * g_vb_stride), first, g_vb_stride);
		IDirect3DVertexBuffer9_Unlock(g_vb);
	}
}

static void record_draw(IDirect3DDevice9 *dev, const char *call, UINT prim, INT base, UINT min_index, UINT verts,
                        UINT start, UINT count, const void *up, UINT up_stride, const void *up_idx, D3DFORMAT up_fmt)
{
	FILE *f = gfxcap_draws();
	int i, first = 1;
	if (!g_capturing || !f)
		return;
	if (g_vs_dumped != g_vs_version) { g_vs_blob = gfxcap_blob(g_vsc, sizeof(g_vsc)); g_vs_dumped = g_vs_version; }
	if (g_ps_dumped != g_ps_version) { g_ps_blob = gfxcap_blob(g_psc, sizeof(g_psc)); g_ps_dumped = g_ps_version; }
	if (g_rs_dumped != g_rs_version) { g_rs_blob = gfxcap_blob(g_rs, sizeof(g_rs)); g_rs_dumped = g_rs_version; }
	if (g_ss_dumped != g_ss_version) { g_ss_blob = gfxcap_blob(g_ss, sizeof(g_ss)); g_ss_dumped = g_ss_version; }
	fprintf(f, "{\"d\":%u,\"pass\":%u,\"call\":\"%s\",\"prim\":%u,\"base\":%d,\"min\":%u,\"nv\":%u,\"start\":%u,\"count\":%u,",
		g_draw_index, g_pass_index, call, prim, base, min_index, verts, start, count);
	write_events(f);
	fprintf(f, ",\"vs\":\"%016llx\",\"ps\":\"%016llx\",\"vsc\":\"%016llx\",\"psc\":\"%016llx\",\"rs\":\"%016llx\",\"ss\":\"%016llx\","
		"\"rt\":\"%p\",\"vb\":[\"%p\",%u,%u],\"decl\":\"%p\",\"tex\":[",
		(unsigned long long)shader_hash(g_vs, FALSE), (unsigned long long)shader_hash(g_ps, TRUE),
		(unsigned long long)g_vs_blob, (unsigned long long)g_ps_blob, (unsigned long long)g_rs_blob,
		(unsigned long long)g_ss_blob, (void *)g_rt, (void *)g_vb, g_vb_offset, g_vb_stride, (void *)g_decl);
	for (i = 0; i < SAMPLERS; i++) {
		if (!g_tex[i])
			continue;
		if (!first)
			fputc(',', f);
		first = 0;
		write_texture(dev, f, i, g_tex[i]);
	}
	fputc(']', f);
	write_vertices(dev, f, call, prim, base, min_index, verts, start, count, up, up_stride, up_idx, up_fmt);
	fputs("}\n", f);
	g_draw_index++;
	g_draws_in_pass++;
}

/* ---- frame boundary ------------------------------------------------------------------------------ */
static void refresh_rt(IDirect3DDevice9 *dev);

static void on_present(IDirect3DDevice9 *dev)
{
	static BOOL announced;
	if (!announced) {
		announced = TRUE;
		gfxcap_log("first Present seen: capturing is live");
	}
	if (!g_rt)
		refresh_rt(dev);
	if (g_capturing) {
		char path[MAX_PATH];
		IDirect3DSurface9 *back = NULL;
		dump_pass(dev, "present");
		if (SUCCEEDED(IDirect3DDevice9_GetBackBuffer(dev, 0, 0, D3DBACKBUFFER_TYPE_MONO, &back))) {
			sprintf_s(path, MAX_PATH, "%s\\final.png", gfxcap_capture_dir());
			save_surface(dev, back, path, D3DXIFF_PNG);
			sprintf_s(path, MAX_PATH, "%s\\final.dds", gfxcap_capture_dir());
			save_surface(dev, back, path, D3DXIFF_DDS);
			IDirect3DSurface9_Release(back);
		}
		gfxcap_end_capture();
		g_capturing = FALSE;
	}
	if (g_capture_next) {
		g_capture_next = FALSE;
		if (gfxcap_begin_capture()) {
			D3DSURFACE_DESC desc;
			memset(&desc, 0, sizeof(desc));
			if (g_rt)
				IDirect3DSurface9_GetDesc(g_rt, &desc);
			fprintf(gfxcap_draws(), "{\"game\":\"t5\",\"api\":\"d3d9\",\"textures\":%d,\"w\":%u,\"h\":%u}\n",
				gfxcap_want_textures(), desc.Width, desc.Height);
			g_capturing = TRUE;
			g_draw_index = g_pass_index = g_draws_in_pass = 0;
			gfxcap_map_clear(&g_tex_dumped);
			g_vs_dumped = g_ps_dumped = g_rs_dumped = g_ss_dumped = 0;
		}
	}
	if (gfxcap_hotkey())
		g_capture_next = TRUE;
}

/* ---- hooks --------------------------------------------------------------------------------------- */
static HRESULT STDMETHODCALLTYPE h_Present(IDirect3DDevice9 *dev, const RECT *a, const RECT *b, HWND w, const RGNDATA *r)
{
	on_present(dev);
	return ORIG(dev)->Present(dev, a, b, w, r);
}

static HRESULT STDMETHODCALLTYPE h_SwapPresent(IDirect3DSwapChain9 *sc, const RECT *a, const RECT *b, HWND w,
                                               const RGNDATA *r, DWORD flags)
{
	IDirect3DDevice9 *dev = NULL;
	if (SUCCEEDED(IDirect3DSwapChain9_GetDevice(sc, &dev)) && dev) {
		on_present(dev);
		IDirect3DDevice9_Release(dev);
	}
	return SC_ORIG(sc)->Present(sc, a, b, w, r, flags);
}

static void refresh_rt(IDirect3DDevice9 *dev)
{
	IDirect3DSurface9 *rt = NULL;
	if (SUCCEEDED(IDirect3DDevice9_GetRenderTarget(dev, 0, &rt)) && rt) {
		g_rt = rt;
		IDirect3DSurface9_Release(rt); /* a shadow, not a reference */
	}
}

static HRESULT STDMETHODCALLTYPE h_Reset(IDirect3DDevice9 *dev, D3DPRESENT_PARAMETERS *pp)
{
	HRESULT hr;
	g_capturing = FALSE;
	hr = ORIG(dev)->Reset(dev, pp);
	if (SUCCEEDED(hr))
		refresh_rt(dev);
	return hr;
}

static HRESULT STDMETHODCALLTYPE h_SetRenderTarget(IDirect3DDevice9 *dev, DWORD index, IDirect3DSurface9 *rt)
{
	if (index == 0 && rt != g_rt) {
		dump_pass(dev, "rt");
		g_rt = rt;
	}
	return ORIG(dev)->SetRenderTarget(dev, index, rt);
}

static HRESULT STDMETHODCALLTYPE h_SetTexture(IDirect3DDevice9 *dev, DWORD sampler, IDirect3DBaseTexture9 *tex)
{
	int slot = sampler_slot(sampler);
	if (slot >= 0)
		g_tex[slot] = tex;
	return ORIG(dev)->SetTexture(dev, sampler, tex);
}

static HRESULT STDMETHODCALLTYPE h_SetVertexShader(IDirect3DDevice9 *dev, IDirect3DVertexShader9 *s)
{
	g_vs = s;
	return ORIG(dev)->SetVertexShader(dev, s);
}

static HRESULT STDMETHODCALLTYPE h_SetPixelShader(IDirect3DDevice9 *dev, IDirect3DPixelShader9 *s)
{
	g_ps = s;
	return ORIG(dev)->SetPixelShader(dev, s);
}

static HRESULT STDMETHODCALLTYPE h_SetVertexShaderConstantF(IDirect3DDevice9 *dev, UINT start, const float *v, UINT n)
{
	if (v && start < VS_REGS) {
		UINT count = min(n, VS_REGS - start);
		memcpy(g_vsc[start], v, count * 16);
		g_vs_version++;
	}
	return ORIG(dev)->SetVertexShaderConstantF(dev, start, v, n);
}

static HRESULT STDMETHODCALLTYPE h_SetPixelShaderConstantF(IDirect3DDevice9 *dev, UINT start, const float *v, UINT n)
{
	if (v && start < PS_REGS) {
		UINT count = min(n, PS_REGS - start);
		memcpy(g_psc[start], v, count * 16);
		g_ps_version++;
	}
	return ORIG(dev)->SetPixelShaderConstantF(dev, start, v, n);
}

static HRESULT STDMETHODCALLTYPE h_SetRenderState(IDirect3DDevice9 *dev, D3DRENDERSTATETYPE state, DWORD value)
{
	if ((unsigned)state < 256 && g_rs[state] != value) {
		g_rs[state] = value;
		g_rs_version++;
	}
	return ORIG(dev)->SetRenderState(dev, state, value);
}

static HRESULT STDMETHODCALLTYPE h_SetSamplerState(IDirect3DDevice9 *dev, DWORD sampler, D3DSAMPLERSTATETYPE type, DWORD value)
{
	int slot = sampler_slot(sampler);
	if (slot >= 0 && (unsigned)type < 14 && g_ss[slot][type] != value) {
		g_ss[slot][type] = value;
		g_ss_version++;
	}
	return ORIG(dev)->SetSamplerState(dev, sampler, type, value);
}

static HRESULT STDMETHODCALLTYPE h_SetStreamSource(IDirect3DDevice9 *dev, UINT stream, IDirect3DVertexBuffer9 *vb,
                                                   UINT offset, UINT stride)
{
	if (stream == 0) {
		g_vb = vb;
		g_vb_offset = offset;
		g_vb_stride = stride;
	}
	return ORIG(dev)->SetStreamSource(dev, stream, vb, offset, stride);
}

static HRESULT STDMETHODCALLTYPE h_SetVertexDeclaration(IDirect3DDevice9 *dev, IDirect3DVertexDeclaration9 *decl)
{
	g_decl = decl;
	return ORIG(dev)->SetVertexDeclaration(dev, decl);
}

static HRESULT STDMETHODCALLTYPE h_DrawPrimitive(IDirect3DDevice9 *dev, D3DPRIMITIVETYPE p, UINT start, UINT count)
{
	record_draw(dev, "DP", p, 0, 0, 0, start, count, NULL, 0, NULL, D3DFMT_UNKNOWN);
	return ORIG(dev)->DrawPrimitive(dev, p, start, count);
}

static HRESULT STDMETHODCALLTYPE h_DrawIndexedPrimitive(IDirect3DDevice9 *dev, D3DPRIMITIVETYPE p, INT base, UINT min_index,
                                                        UINT verts, UINT start, UINT count)
{
	record_draw(dev, "DIP", p, base, min_index, verts, start, count, NULL, 0, NULL, D3DFMT_UNKNOWN);
	return ORIG(dev)->DrawIndexedPrimitive(dev, p, base, min_index, verts, start, count);
}

static HRESULT STDMETHODCALLTYPE h_DrawPrimitiveUP(IDirect3DDevice9 *dev, D3DPRIMITIVETYPE p, UINT count, const void *data, UINT stride)
{
	record_draw(dev, "DPUP", p, 0, 0, 0, 0, count, data, stride, NULL, D3DFMT_UNKNOWN);
	return ORIG(dev)->DrawPrimitiveUP(dev, p, count, data, stride);
}

static HRESULT STDMETHODCALLTYPE h_DrawIndexedPrimitiveUP(IDirect3DDevice9 *dev, D3DPRIMITIVETYPE p, UINT min_index, UINT verts,
                                                          UINT count, const void *idx, D3DFORMAT fmt, const void *data, UINT stride)
{
	record_draw(dev, "DIPUP", p, 0, min_index, verts, 0, count, data, stride, idx, fmt);
	return ORIG(dev)->DrawIndexedPrimitiveUP(dev, p, min_index, verts, count, idx, fmt, data, stride);
}

static HRESULT STDMETHODCALLTYPE h_Clear(IDirect3DDevice9 *dev, DWORD n, const D3DRECT *rects, DWORD flags, D3DCOLOR color,
                                         float z, DWORD stencil)
{
	if (g_capturing && gfxcap_draws())
		fprintf(gfxcap_draws(), "{\"clear\":%u,\"pass\":%u,\"flags\":%lu,\"color\":%lu,\"z\":%g,\"rt\":\"%p\"}\n",
			g_draw_index, g_pass_index, flags, color, z, (void *)g_rt);
	return ORIG(dev)->Clear(dev, n, rects, flags, color, z, stencil);
}

#define HOOK(vt, field, hook) ((vt)->field = (hook))

static void hook_device(IDirect3DDevice9 *dev)
{
	IDirect3DDevice9Vtbl *vt = dev->lpVtbl;
	IDirect3DSwapChain9 *sc = NULL;
	DWORD old;
	int i;
	for (i = 0; i < MAX_CLASSES && g_dev_class[i].vt && g_dev_class[i].vt != vt; i++)
		;
	if (i == MAX_CLASSES || g_dev_class[i].vt == vt)
		return;   /* hooked already (or no room) */
	g_dev_class[i].orig = *vt;
	g_dev_class[i].vt = vt;
	VirtualProtect(vt, sizeof(*vt), PAGE_EXECUTE_READWRITE, &old);
	HOOK(vt, Present, h_Present);
	HOOK(vt, Reset, h_Reset);
	HOOK(vt, SetRenderTarget, h_SetRenderTarget);
	HOOK(vt, SetTexture, h_SetTexture);
	HOOK(vt, SetVertexShader, h_SetVertexShader);
	HOOK(vt, SetPixelShader, h_SetPixelShader);
	HOOK(vt, SetVertexShaderConstantF, h_SetVertexShaderConstantF);
	HOOK(vt, SetPixelShaderConstantF, h_SetPixelShaderConstantF);
	HOOK(vt, SetRenderState, h_SetRenderState);
	HOOK(vt, SetSamplerState, h_SetSamplerState);
	HOOK(vt, SetStreamSource, h_SetStreamSource);
	HOOK(vt, SetVertexDeclaration, h_SetVertexDeclaration);
	HOOK(vt, DrawPrimitive, h_DrawPrimitive);
	HOOK(vt, DrawIndexedPrimitive, h_DrawIndexedPrimitive);
	HOOK(vt, DrawPrimitiveUP, h_DrawPrimitiveUP);
	HOOK(vt, DrawIndexedPrimitiveUP, h_DrawIndexedPrimitiveUP);
	HOOK(vt, Clear, h_Clear);
	VirtualProtect(vt, sizeof(*vt), old, &old);
	if (SUCCEEDED(g_dev_class[i].orig.GetSwapChain(dev, 0, &sc)) && sc) {
		IDirect3DSwapChain9Vtbl *svt = sc->lpVtbl;
		int j;
		for (j = 0; j < MAX_CLASSES && g_sc_class[j].vt && g_sc_class[j].vt != svt; j++)
			;
		if (j < MAX_CLASSES && !g_sc_class[j].vt) {
			g_sc_class[j].orig = *svt;
			g_sc_class[j].vt = svt;
			VirtualProtect(svt, sizeof(*svt), PAGE_EXECUTE_READWRITE, &old);
			HOOK(svt, Present, h_SwapPresent);
			VirtualProtect(svt, sizeof(*svt), old, &old);
		}
		sc->lpVtbl->Release(sc);
	}
	refresh_rt(dev);
	load_d3dx();
	gfxcap_log("device class %d hooked (device %p vtable %p present %p dip %p; d3dx %s)", i, (void *)dev, (void *)vt, (void *)g_dev_class[i].orig.Present, (void *)g_dev_class[i].orig.DrawIndexedPrimitive, d3dx_save_surface ? "loaded" : "missing: no pass images");
}

#define PATCH(vt, field, hook, orig) do { if ((vt)->field != (hook)) { *(void **)&(orig) = (void *)(vt)->field; (vt)->field = (hook); } } while (0)

static HRESULT STDMETHODCALLTYPE h_CreateDevice(IDirect3D9 *d3d, UINT adapter, D3DDEVTYPE type, HWND focus, DWORD flags,
                                                D3DPRESENT_PARAMETERS *pp, IDirect3DDevice9 **out)
{
	HRESULT hr = o_CreateDevice(d3d, adapter, type, focus, flags, pp, out);
	if (SUCCEEDED(hr) && out && *out)
		hook_device(*out);
	gfxcap_log("CreateDevice flags 0x%lx -> 0x%lx", flags, hr);
	return hr;
}

static void hook_d3d(IDirect3D9 *d3d)
{
	IDirect3D9Vtbl *vt = d3d->lpVtbl;
	DWORD old;
	VirtualProtect(vt, sizeof(*vt), PAGE_EXECUTE_READWRITE, &old);
	PATCH(vt, CreateDevice, h_CreateDevice, o_CreateDevice);
	VirtualProtect(vt, sizeof(*vt), old, &old);
}

/* ---- exports ------------------------------------------------------------------------------------- */
IDirect3D9 *WINAPI cap_Direct3DCreate9(UINT sdk)
{
	IDirect3D9 *d3d = real_Direct3DCreate9 ? real_Direct3DCreate9(sdk) : NULL;
	if (d3d && g_active)
		hook_d3d(d3d);
	return d3d;
}

HRESULT WINAPI cap_Direct3DCreate9Ex(UINT sdk, IDirect3D9Ex **out)
{
	HRESULT hr = real_Direct3DCreate9Ex ? real_Direct3DCreate9Ex(sdk, out) : E_NOTIMPL;
	if (SUCCEEDED(hr) && out && *out && g_active)
		hook_d3d((IDirect3D9 *)*out);
	return hr;
}

int WINAPI cap_D3DPERF_BeginEvent(D3DCOLOR color, LPCWSTR name)
{
	if (g_event_depth < MAX_EVENT_DEPTH)
		wcsncpy_s(g_events[g_event_depth], 96, name ? name : L"", _TRUNCATE);
	g_event_depth++;
	return real_BeginEvent ? real_BeginEvent(color, name) : g_event_depth - 1;
}

int WINAPI cap_D3DPERF_EndEvent(void)
{
	if (g_event_depth > 0)
		g_event_depth--;
	return real_EndEvent ? real_EndEvent() : g_event_depth;
}

void WINAPI cap_D3DPERF_SetMarker(D3DCOLOR color, LPCWSTR name)
{
	if (real_SetMarker)
		real_SetMarker(color, name);
}

#ifdef GFXCAP_INJECT
/* Injected into a game already running (Plutonium T5 hangs with a d3d9.dll in front of the system one).
   Direct3D 9 gives every device its own copy of the method table, a fixed distance into the device object
   (the object's first field points at it) -- six throwaway devices, six tables, one set of functions. So the
   game's device is found in memory: an object whose first field points that far ahead, into a table of the
   same draw functions, whose focus window is a visible window of this process. That device's table is hooked. */
static int table_matches(const IDirect3DDevice9Vtbl *t, const IDirect3DDevice9Vtbl *ref)
{
	int n = 0;
	n += t->DrawIndexedPrimitive == ref->DrawIndexedPrimitive;
	n += t->DrawPrimitive == ref->DrawPrimitive;
	n += t->SetTexture == ref->SetTexture;
	n += t->SetRenderState == ref->SetRenderState;
	n += t->SetPixelShaderConstantF == ref->SetPixelShaderConstantF;
	n += t->SetVertexShaderConstantF == ref->SetVertexShaderConstantF;
	n += t->GetBackBuffer == ref->GetBackBuffer;
	n += t->StretchRect == ref->StretchRect;
	n += t->GetCreationParameters == ref->GetCreationParameters;
	return n;
}

static int find_devices(uintptr_t skip, uintptr_t offset, const IDirect3DDevice9Vtbl *ref, IDirect3DDevice9 **found, int max)
{
	MEMORY_BASIC_INFORMATION mbi;
	uintptr_t at = 0x10000;
	int count = 0;
	DWORD pid = GetCurrentProcessId();
	while (at < 0xFFFE0000 && VirtualQuery((void *)at, &mbi, sizeof(mbi)) == sizeof(mbi)) {
		uintptr_t base = (uintptr_t)mbi.BaseAddress, end = base + mbi.RegionSize;
		if (mbi.State == MEM_COMMIT && mbi.Type == MEM_PRIVATE && (mbi.Protect & (PAGE_READWRITE | PAGE_EXECUTE_READWRITE))
				&& !(mbi.Protect & PAGE_GUARD)) {
			uintptr_t a;
			__try {
				for (a = base; a + 4 <= end && count < max; a += 4) {
					const IDirect3DDevice9Vtbl *t;
					D3DDEVICE_CREATION_PARAMETERS cp;
					DWORD owner = 0;
					if (*(uintptr_t *)a != a + offset || a == skip)
						continue;
					t = (const IDirect3DDevice9Vtbl *)(a + offset);
					if (table_matches(t, ref) < 7)
						continue;
					memset(&cp, 0, sizeof(cp));
					if (FAILED(ref->GetCreationParameters((IDirect3DDevice9 *)a, &cp)) || !IsWindow(cp.hFocusWindow))
						continue;
					GetWindowThreadProcessId(cp.hFocusWindow, &owner);
					if (owner != pid || !IsWindowVisible(cp.hFocusWindow))
						continue;
					found[count++] = (IDirect3DDevice9 *)a;
					gfxcap_log("inject: the game's device %p (window %p, flags 0x%lx)", (void *)a, (void *)cp.hFocusWindow,
						cp.BehaviorFlags);
				}
			} __except (EXCEPTION_EXECUTE_HANDLER) {
				/* the region went away while being read */
			}
		}
		if (end <= at)
			break;
		at = end;
	}
	return count;
}

static DWORD WINAPI inject_install(LPVOID unused)
{
	IDirect3D9 *d3d;
	IDirect3DDevice9 *dev = NULL, *found[4];
	IDirect3DDevice9Vtbl ref;
	D3DPRESENT_PARAMETERS pp;
	HRESULT hr;
	int n = 0, i;
	HWND wnd = CreateWindowExA(0, "STATIC", "gfxcap", WS_POPUP, 0, 0, 8, 8, NULL, NULL, NULL, NULL);
	(void)unused;
	d3d = real_Direct3DCreate9 ? real_Direct3DCreate9(D3D_SDK_VERSION) : NULL;
	if (!d3d || !wnd) {
		gfxcap_log("inject: no Direct3D 9 (%p) or window", (void *)d3d);
		return 0;
	}
	memset(&pp, 0, sizeof(pp));
	pp.Windowed = TRUE;
	pp.SwapEffect = D3DSWAPEFFECT_DISCARD;
	pp.BackBufferFormat = D3DFMT_UNKNOWN;
	pp.hDeviceWindow = wnd;
	/* The probe device can fail while the game holds the screen (exclusive fullscreen; 2026-10-06: three injections in a
	   row found no device without a word why). Retried for a few seconds, then a NULLREF device: no drawing, but the same
	   device class and table offset, which is all the scan needs. */
	hr = E_FAIL;
	for (i = 0; i < 10 && FAILED(hr); i++) {
		if (i)
			Sleep(500);
		hr = IDirect3D9_CreateDevice(d3d, D3DADAPTER_DEFAULT, D3DDEVTYPE_HAL, wnd,
			D3DCREATE_HARDWARE_VERTEXPROCESSING | D3DCREATE_FPU_PRESERVE | D3DCREATE_MULTITHREADED, &pp, &dev);
		if (FAILED(hr))
			hr = IDirect3D9_CreateDevice(d3d, D3DADAPTER_DEFAULT, D3DDEVTYPE_HAL, wnd,
				D3DCREATE_SOFTWARE_VERTEXPROCESSING | D3DCREATE_FPU_PRESERVE | D3DCREATE_MULTITHREADED, &pp, &dev);
		if (FAILED(hr))
			gfxcap_log("inject: probe device failed (0x%08lx), attempt %d", (unsigned long)hr, i + 1);
	}
	if (FAILED(hr)) {
		hr = IDirect3D9_CreateDevice(d3d, D3DADAPTER_DEFAULT, D3DDEVTYPE_NULLREF, wnd,
			D3DCREATE_SOFTWARE_VERTEXPROCESSING | D3DCREATE_FPU_PRESERVE, &pp, &dev);
		gfxcap_log("inject: NULLREF probe device: 0x%08lx", (unsigned long)hr);
	}
	if (SUCCEEDED(hr) && dev) {
		uintptr_t offset = (uintptr_t)dev->lpVtbl - (uintptr_t)dev;
		ref = *dev->lpVtbl;
		n = find_devices((uintptr_t)dev, offset, &ref, found, 4);
		dev->lpVtbl->Release(dev);
		gfxcap_log("inject: table offset 0x%lx, %d game device(s) found", (unsigned long)offset, n);
	}
	for (i = 0; i < n; i++)
		hook_device(found[i]);
	g_rt = NULL;   /* read from the game's device on its first Present */
	IDirect3D9_Release(d3d);
	DestroyWindow(wnd);
	gfxcap_log("inject: %s; F11 captures a frame, F10 with textures", n ? "hooked" : "NO GAME DEVICE FOUND");
	return 0;
}

BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID reserved)
{
	(void)inst;
	(void)reserved;
	if (reason == DLL_PROCESS_ATTACH) {
		DisableThreadLibraryCalls(inst);
		g_real_dll = GetModuleHandleW(L"d3d9.dll");
		if (!g_real_dll)
			return FALSE;
		real_Direct3DCreate9 = (IDirect3D9 *(WINAPI *)(UINT))GetProcAddress(g_real_dll, "Direct3DCreate9");
		g_active = TRUE;
		gfxcap_set_game("t5");
		gfxcap_log("gfxcap d3d9 injected");
		CloseHandle(CreateThread(NULL, 0, inject_install, NULL, 0, NULL));
	}
	return TRUE;
}
#else
BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID reserved)
{
	(void)inst;
	(void)reserved;
	if (reason == DLL_PROCESS_ATTACH) {
		g_real_dll = gfxcap_load_real(L"d3d9.dll");
		if (!g_real_dll)
			return FALSE;
		gfxcap_resolve_exports(g_real_dll);
		real_Direct3DCreate9 = (IDirect3D9 *(WINAPI *)(UINT))GetProcAddress(g_real_dll, "Direct3DCreate9");
		real_Direct3DCreate9Ex = (HRESULT (WINAPI *)(UINT, IDirect3D9Ex **))GetProcAddress(g_real_dll, "Direct3DCreate9Ex");
		real_BeginEvent = (int (WINAPI *)(D3DCOLOR, LPCWSTR))GetProcAddress(g_real_dll, "D3DPERF_BeginEvent");
		real_EndEvent = (int (WINAPI *)(void))GetProcAddress(g_real_dll, "D3DPERF_EndEvent");
		real_SetMarker = (void (WINAPI *)(D3DCOLOR, LPCWSTR))GetProcAddress(g_real_dll, "D3DPERF_SetMarker");
		g_active = gfxcap_active_process();
		if (g_active) {
			gfxcap_set_game("t5");
			gfxcap_log("gfxcap d3d9 loaded");
		}
	}
	return TRUE;
}
#endif
