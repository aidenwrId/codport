/*
 * gfxcap for Black Ops II (Direct3D 11). Built two ways: a d3d11.dll proxy (the offline self-test) and
 * gfxcap_t6.dll, injected into the running game (tools/gfxcap/lan_capture.py).
 *
 * Black Ops II draws the lit world, the depth prepass and the shadow maps on worker threads into DEFERRED
 * contexts and replays them on the immediate context as command lists (RB_DrawDepthPrepassCommandBuffer,
 * R_DrawLitCmd: FinishCommandList; ExecuteCommandList on dx.context) -- hooking the immediate context alone saw
 * only the shadow casters (v138 captures). So every context of the game's device is hooked: the immediate one,
 * and the deferred ones found in memory (an object whose first field points 4 bytes on, into a table of
 * d3d11.dll functions, that says it is deferred and belongs to the game's device). Each keeps its own
 * originals; the runtime rewrites a context's inline table (after Present, after FinishCommandList), so the
 * hooks are put back after both.
 *
 * Constants: a deferred context's Map(WRITE_DISCARD) data is not in the buffer until the command list runs, so
 * what each context wrote into each constant buffer is kept at Unmap and recorded with its draws; the immediate
 * context's buffers are also read back from the GPU when nothing was mapped this frame. Worker-thread draws never
 * touch the immediate context (it is not thread-safe). Passes are the immediate context's render targets.
 */
#define CINTERFACE
#define COBJMACROS
#include "common.h"

#include <d3d11.h>
#include <dxgi.h>
#include <psapi.h>

static HMODULE g_real_dll;
static BOOL g_active;

typedef HRESULT (WINAPI *create_device_fn)(IDXGIAdapter *, D3D_DRIVER_TYPE, HMODULE, UINT, const D3D_FEATURE_LEVEL *,
	UINT, UINT, ID3D11Device **, D3D_FEATURE_LEVEL *, ID3D11DeviceContext **);
typedef HRESULT (WINAPI *create_device_sc_fn)(IDXGIAdapter *, D3D_DRIVER_TYPE, HMODULE, UINT, const D3D_FEATURE_LEVEL *,
	UINT, UINT, const DXGI_SWAP_CHAIN_DESC *, IDXGISwapChain **, ID3D11Device **, D3D_FEATURE_LEVEL *,
	ID3D11DeviceContext **);
static create_device_fn real_CreateDevice;
static create_device_sc_fn real_CreateDeviceAndSwapChain;

static ID3D11Device *g_device;
static ID3D11DeviceContext *g_ctx;        /* the immediate context */
static CRITICAL_SECTION g_lock;

static gfxcap_map g_shader_hash;   /* shader object -> bytecode hash */
static gfxcap_map g_tex_dumped;
static gfxcap_map g_cb_shadow;     /* (context, buffer) -> blob of what that context last wrote into it */

/* Buffers a deferred draw read without mapping them this frame: read back on the render thread at the end. */
#define MAX_LATE 2048
static ID3D11Buffer *g_late[MAX_LATE];
static int g_late_count;
static gfxcap_map g_late_seen;

/* Render targets the deferred contexts drew into during a capture: saved once, at the frame's end (the lit
   scene is drawn inside command lists, so the immediate context's pass dumps never see it). */
#define MAX_DRT 32
static struct { ID3D11Resource *res; DXGI_FORMAT fmt; } g_drt[MAX_DRT];
static int g_drt_count;

static void note_deferred_rt(ID3D11RenderTargetView *rtv)
{
	ID3D11Resource *res = NULL;
	D3D11_RENDER_TARGET_VIEW_DESC vd;
	int i;
	if (!rtv)
		return;
	ID3D11RenderTargetView_GetResource(rtv, &res);
	if (!res)
		return;
	for (i = 0; i < g_drt_count; i++) {
		if (g_drt[i].res == res) {
			ID3D11Resource_Release(res);
			return;
		}
	}
	if (g_drt_count >= MAX_DRT) {
		ID3D11Resource_Release(res);
		return;
	}
	ID3D11RenderTargetView_GetDesc(rtv, &vd);
	g_drt[g_drt_count].res = res;   /* the reference is kept until it is saved */
	g_drt[g_drt_count].fmt = vd.Format;
	g_drt_count++;
}

static volatile BOOL g_capturing;
static BOOL g_capture_next;
static unsigned g_draw_index, g_pass_index, g_draws_in_pass;
static ID3D11Resource *g_rt;       /* the immediate context's render target 0 (a shadow, no reference) */
static DXGI_FORMAT g_rt_format;

/* ---- contexts ------------------------------------------------------------------------------------ */
#define MAX_CTX 32
typedef struct {
	ID3D11DeviceContext *ctx;
	ID3D11DeviceContextVtbl orig;
	BOOL deferred;
	struct { ID3D11Resource *res; void *data; UINT size; } pending[8];   /* Map -> Unmap of constant buffers */
	volatile LONG calls;   /* draws seen through the hooks (diagnostics) */
} ctx_entry;
static ctx_entry g_ctxs[MAX_CTX];
static volatile LONG g_ctx_count;

static ctx_entry *ctx_of(ID3D11DeviceContext *c)
{
	LONG i, n = g_ctx_count;
	for (i = 0; i < n; i++)
		if (g_ctxs[i].ctx == c)
			return &g_ctxs[i];
	/* A context whose table the runtime copied from a hooked one: the originals of its own kind. */
	for (i = 0; i < n; i++)
		if (g_ctxs[i].deferred == (c->lpVtbl->GetType(c) == D3D11_DEVICE_CONTEXT_DEFERRED))
			return &g_ctxs[i];
	return &g_ctxs[0];
}
#define O(c) (&ctx_of(c)->orig)

static HRESULT (STDMETHODCALLTYPE *o_CreateVertexShader)(ID3D11Device *, const void *, SIZE_T, ID3D11ClassLinkage *, ID3D11VertexShader **);
static HRESULT (STDMETHODCALLTYPE *o_CreatePixelShader)(ID3D11Device *, const void *, SIZE_T, ID3D11ClassLinkage *, ID3D11PixelShader **);
static HRESULT (STDMETHODCALLTYPE *o_Present)(IDXGISwapChain *, UINT, UINT);

static UINT calc_sub(UINT mip, UINT slice, UINT mips) { return mip + slice * mips; }
static uintptr_t shadow_key(void *ctx, void *res) { return ((uintptr_t)ctx * 2654435761u) ^ (uintptr_t)res; }

/* ---- staging readback (immediate context, render thread only) ------------------------------------ */
#define STAGING_POOL 32
static struct { UINT size; ID3D11Buffer *buffer; } g_staging[STAGING_POOL];

static ID3D11Buffer *staging_buffer(UINT size)
{
	int i;
	D3D11_BUFFER_DESC desc;
	for (i = 0; i < STAGING_POOL; i++)
		if (g_staging[i].buffer && g_staging[i].size == size)
			return g_staging[i].buffer;
	for (i = 0; i < STAGING_POOL; i++) {
		if (g_staging[i].buffer)
			continue;
		memset(&desc, 0, sizeof(desc));
		desc.ByteWidth = size;
		desc.Usage = D3D11_USAGE_STAGING;
		desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
		if (FAILED(ID3D11Device_CreateBuffer(g_device, &desc, NULL, &g_staging[i].buffer)))
			return NULL;
		g_staging[i].size = size;
		return g_staging[i].buffer;
	}
	return NULL;
}

static uint64_t read_buffer(ID3D11Buffer *buffer, UINT size)
{
	D3D11_MAPPED_SUBRESOURCE mapped;
	ID3D11Buffer *staging = staging_buffer(size);
	const ID3D11DeviceContextVtbl *o = &g_ctxs[0].orig;
	uint64_t id = 0;
	if (!staging)
		return 0;
	ID3D11DeviceContext_CopyResource(g_ctx, (ID3D11Resource *)staging, (ID3D11Resource *)buffer);
	if (SUCCEEDED(o->Map(g_ctx, (ID3D11Resource *)staging, 0, D3D11_MAP_READ, 0, &mapped))) {
		id = gfxcap_blob(mapped.pData, size);
		o->Unmap(g_ctx, (ID3D11Resource *)staging, 0);
	}
	return id;
}

/* `size` bytes of `buffer` from `at`, through one fixed staging buffer (dynamic vertex and index ranges vary in size
   and would exhaust the pool). 0 when the range does not fit. Immediate context, render thread only. */
#define RANGE_STAGING_BYTES (4u << 20)
static ID3D11Buffer *g_range_staging;

static uint64_t read_range(ID3D11Buffer *buffer, UINT at, UINT size)
{
	D3D11_MAPPED_SUBRESOURCE mapped;
	D3D11_BUFFER_DESC desc;
	D3D11_BOX box;
	const ID3D11DeviceContextVtbl *o = &g_ctxs[0].orig;
	uint64_t id = 0;
	if (!size || size > RANGE_STAGING_BYTES)
		return 0;
	ID3D11Buffer_GetDesc(buffer, &desc);
	if (at >= desc.ByteWidth)
		return 0;
	if (size > desc.ByteWidth - at)
		size = desc.ByteWidth - at;
	if (!g_range_staging) {
		D3D11_BUFFER_DESC sd;
		memset(&sd, 0, sizeof(sd));
		sd.ByteWidth = RANGE_STAGING_BYTES;
		sd.Usage = D3D11_USAGE_STAGING;
		sd.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
		if (FAILED(ID3D11Device_CreateBuffer(g_device, &sd, NULL, &g_range_staging)))
			return 0;
	}
	box.left = at; box.right = at + size; box.top = 0; box.bottom = 1; box.front = 0; box.back = 1;
	ID3D11DeviceContext_CopySubresourceRegion(g_ctx, (ID3D11Resource *)g_range_staging, 0, 0, 0, 0,
		(ID3D11Resource *)buffer, 0, &box);
	if (SUCCEEDED(o->Map(g_ctx, (ID3D11Resource *)g_range_staging, 0, D3D11_MAP_READ, 0, &mapped))) {
		id = gfxcap_blob(mapped.pData, size);
		o->Unmap(g_ctx, (ID3D11Resource *)g_range_staging, 0);
	}
	return id;
}

/* The vertices (and indices) an effect draw used: only dynamic vertex buffers -- effects, not the world -- on the
   immediate context. Written as "verts":[blob, first vertex, stride] and "inds":[blob, 16|32]. Lets a port's effect
   geometry (a line's width, its vertex colour) be compared with the source game's (2026-10-06: the lighthouse beam). */
static void write_vertices(FILE *f, ID3D11DeviceContext *ctx, ID3D11Buffer *vb, UINT stride, UINT offset,
                           const char *call, UINT count, UINT start, INT base)
{
	D3D11_BUFFER_DESC desc;
	UINT first = 0, last = 0, i;
	if (!vb || !stride || ctx != g_ctx)
		return;
	ID3D11Buffer_GetDesc(vb, &desc);
	if (desc.Usage != D3D11_USAGE_DYNAMIC)
		return;
	if (strcmp(call, "DrawIndexed") == 0) {
		ID3D11Buffer *ib = NULL;
		DXGI_FORMAT fmt;
		UINT ib_offset = 0, isize;
		D3D11_MAPPED_SUBRESOURCE mapped;
		uint64_t ids;
		ID3D11DeviceContext_IAGetIndexBuffer(ctx, &ib, &fmt, &ib_offset);
		if (!ib)
			return;
		isize = fmt == DXGI_FORMAT_R32_UINT ? 4 : 2;
		ids = read_range(ib, ib_offset + start * isize, count * isize);
		fprintf(f, ",\"inds\":[\"%016llx\",%u]", (unsigned long long)ids, isize * 8);
		/* The range the indices reach, from the copy still in the staging buffer. */
		if (ids && SUCCEEDED(g_ctxs[0].orig.Map(g_ctx, (ID3D11Resource *)g_range_staging, 0, D3D11_MAP_READ, 0, &mapped))) {
			first = 0xFFFFFFFFu;
			for (i = 0; i < count; i++) {
				UINT v = isize == 4 ? ((UINT *)mapped.pData)[i] : ((USHORT *)mapped.pData)[i];
				if (v < first) first = v;
				if (v > last) last = v;
			}
			g_ctxs[0].orig.Unmap(g_ctx, (ID3D11Resource *)g_range_staging, 0);
		}
		ID3D11Buffer_Release(ib);
		if (first == 0xFFFFFFFFu || !ids)
			return;
		first += (UINT)base;
		last += (UINT)base;
	} else {
		first = start;
		last = start + count - 1;
	}
	fprintf(f, ",\"verts\":[\"%016llx\",%u,%u]",
		(unsigned long long)read_range(vb, offset + first * stride, (last - first + 1) * stride), first, stride);
}

/* A 2D texture (every mip and slice, or just the top one) to a DDS, through a staging copy. `format`
   overrides a typeless resource format (a view's). Immediate context, render thread only. */
static BOOL save_texture2d(ID3D11Texture2D *tex, DXGI_FORMAT format, BOOL top_only, const char *path)
{
	D3D11_TEXTURE2D_DESC desc, sd;
	ID3D11Texture2D *resolved = NULL, *staging = NULL, *src = tex;
	gfxcap_sub *subs;
	D3D11_MAPPED_SUBRESOURCE *maps;
	UINT mips, slices, count, i, block_rows;
	BOOL ok = FALSE, compressed;
	const ID3D11DeviceContextVtbl *o = &g_ctxs[0].orig;
	ID3D11Texture2D_GetDesc(tex, &desc);
	if (!format)
		format = desc.Format;
	if (desc.SampleDesc.Count > 1) {
		sd = desc;
		sd.SampleDesc.Count = 1;
		sd.SampleDesc.Quality = 0;
		sd.BindFlags = 0;
		sd.MiscFlags = 0;
		sd.Format = format;
		if (FAILED(ID3D11Device_CreateTexture2D(g_device, &sd, NULL, &resolved)))
			return FALSE;
		ID3D11DeviceContext_ResolveSubresource(g_ctx, (ID3D11Resource *)resolved, 0, (ID3D11Resource *)tex, 0, format);
		src = resolved;
		desc = sd;
	}
	mips = top_only ? 1 : desc.MipLevels;
	slices = top_only ? 1 : desc.ArraySize;
	sd = desc;
	sd.MipLevels = mips;
	sd.ArraySize = slices;
	sd.Usage = D3D11_USAGE_STAGING;
	sd.BindFlags = 0;
	sd.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
	sd.MiscFlags = 0;
	sd.SampleDesc.Count = 1;
	sd.SampleDesc.Quality = 0;
	if (FAILED(ID3D11Device_CreateTexture2D(g_device, &sd, NULL, &staging))) {
		if (resolved)
			ID3D11Texture2D_Release(resolved);
		return FALSE;
	}
	for (i = 0; i < slices; i++) {
		UINT m;
		for (m = 0; m < mips; m++)
			ID3D11DeviceContext_CopySubresourceRegion(g_ctx, (ID3D11Resource *)staging, calc_sub(m, i, mips), 0, 0, 0,
				(ID3D11Resource *)src, calc_sub(m, i, desc.MipLevels), NULL);
	}
	count = mips * slices;
	subs = (gfxcap_sub *)calloc(count, sizeof(gfxcap_sub));
	maps = (D3D11_MAPPED_SUBRESOURCE *)calloc(count, sizeof(D3D11_MAPPED_SUBRESOURCE));
	compressed = (format >= DXGI_FORMAT_BC1_TYPELESS && format <= DXGI_FORMAT_BC5_SNORM)
		|| (format >= DXGI_FORMAT_BC6H_TYPELESS && format <= DXGI_FORMAT_BC7_UNORM_SRGB);
	ok = TRUE;
	for (i = 0; i < count && ok; i++) {
		UINT mip = i % mips, height = max(1u, desc.Height >> mip);
		ok = SUCCEEDED(o->Map(g_ctx, (ID3D11Resource *)staging, i, D3D11_MAP_READ, 0, &maps[i]));
		block_rows = compressed ? max(1u, (height + 3) / 4) : height;
		subs[i].data = maps[i].pData;
		subs[i].pitch = maps[i].RowPitch;
		subs[i].rows = block_rows;
	}
	if (ok)
		ok = gfxcap_write_dds(path, format, desc.Width, desc.Height, mips, slices,
			(desc.MiscFlags & D3D11_RESOURCE_MISC_TEXTURECUBE) && !top_only && slices % 6 == 0, subs, count);
	for (i = 0; i < count; i++)
		if (maps[i].pData)
			o->Unmap(g_ctx, (ID3D11Resource *)staging, i);
	free(subs);
	free(maps);
	ID3D11Texture2D_Release(staging);
	if (resolved)
		ID3D11Texture2D_Release(resolved);
	return ok;
}

/* ---- passes (immediate context) ------------------------------------------------------------------ */
static void dump_pass(const char *why)
{
	char path[MAX_PATH];
	D3D11_RESOURCE_DIMENSION dim;
	D3D11_TEXTURE2D_DESC desc;
	FILE *f = gfxcap_draws();
	if (!g_capturing || !g_rt || !g_draws_in_pass || !f)
		return;
	ID3D11Resource_GetType(g_rt, &dim);
	memset(&desc, 0, sizeof(desc));
	if (dim == D3D11_RESOURCE_DIMENSION_TEXTURE2D) {
		ID3D11Texture2D_GetDesc((ID3D11Texture2D *)g_rt, &desc);
		sprintf_s(path, MAX_PATH, "%s\\passes\\%04u.dds", gfxcap_capture_dir(), g_pass_index);
		save_texture2d((ID3D11Texture2D *)g_rt, g_rt_format, TRUE, path);
	}
	fprintf(f, "{\"pass\":%u,\"file\":\"passes/%04u.dds\",\"rt\":\"%p\",\"fmt\":%u,\"w\":%u,\"h\":%u,\"draws\":%u,\"why\":\"%s\"}\n",
		g_pass_index, g_pass_index, (void *)g_rt, (unsigned)g_rt_format, desc.Width, desc.Height, g_draws_in_pass, why);
	g_pass_index++;
	g_draws_in_pass = 0;
}

static void set_rt(ID3D11RenderTargetView *rtv)
{
	ID3D11Resource *res = NULL;
	D3D11_RENDER_TARGET_VIEW_DESC vd;
	if (rtv) {
		ID3D11RenderTargetView_GetResource(rtv, &res);
		ID3D11RenderTargetView_GetDesc(rtv, &vd);
	}
	if (res != g_rt) {
		dump_pass("rt");
		g_rt = res;
		g_rt_format = rtv ? vd.Format : DXGI_FORMAT_UNKNOWN;
	}
	if (res)
		ID3D11Resource_Release(res);
}

/* ---- draws --------------------------------------------------------------------------------------- */
static uint64_t shader_hash(void *shader)
{
	uint64_t h = 0;
	if (shader)
		gfxcap_map_get(&g_shader_hash, (uintptr_t)shader, &h);
	return h;
}

static void write_cbuffers(FILE *f, const char *key, ID3D11DeviceContext *ctx, BOOL deferred, ID3D11Buffer **cbs, UINT n)
{
	UINT i;
	int first = 1;
	fprintf(f, ",\"%s\":[", key);
	for (i = 0; i < n; i++) {
		uint64_t id = 0;
		D3D11_BUFFER_DESC desc;
		const char *src = "mapped";
		if (!cbs[i])
			continue;
		ID3D11Buffer_GetDesc(cbs[i], &desc);
		if (!gfxcap_map_get(&g_cb_shadow, shadow_key(ctx, cbs[i]), &id)) {
			if (deferred) {
				src = "late";   /* written before the capture began, or by UpdateSubresource: read at the frame's end */
				if (g_late_count < MAX_LATE && !gfxcap_map_get(&g_late_seen, (uintptr_t)cbs[i], NULL)) {
					gfxcap_map_put(&g_late_seen, (uintptr_t)cbs[i], 1);
					ID3D11Buffer_AddRef(cbs[i]);
					g_late[g_late_count++] = cbs[i];
				}
				fprintf(f, "%s[%u,\"%p\",%u,\"%s\"]", first ? "" : ",", i, (void *)cbs[i], desc.ByteWidth, src);
				first = 0;
				ID3D11Buffer_Release(cbs[i]);
				continue;
			} else {
				id = read_buffer(cbs[i], desc.ByteWidth);
				src = "gpu";
			}
		}
		fprintf(f, "%s[%u,\"%016llx\",%u,\"%s\"]", first ? "" : ",", i, (unsigned long long)id, desc.ByteWidth, src);
		first = 0;
		ID3D11Buffer_Release(cbs[i]);
	}
	fputc(']', f);
}

static void write_srvs(FILE *f, const char *key, BOOL deferred, ID3D11ShaderResourceView **srvs, UINT n)
{
	UINT i;
	int first = 1;
	fprintf(f, ",\"%s\":[", key);
	for (i = 0; i < n; i++) {
		D3D11_SHADER_RESOURCE_VIEW_DESC vd;
		ID3D11Resource *res = NULL;
		D3D11_RESOURCE_DIMENSION dim;
		D3D11_TEXTURE2D_DESC td;
		if (!srvs[i])
			continue;
		ID3D11ShaderResourceView_GetDesc(srvs[i], &vd);
		ID3D11ShaderResourceView_GetResource(srvs[i], &res);
		memset(&td, 0, sizeof(td));
		dim = D3D11_RESOURCE_DIMENSION_UNKNOWN;
		if (res) {
			ID3D11Resource_GetType(res, &dim);
			if (dim == D3D11_RESOURCE_DIMENSION_TEXTURE2D)
				ID3D11Texture2D_GetDesc((ID3D11Texture2D *)res, &td);
		}
		fprintf(f, "%s[%u,\"%p\",%u,%u,%u,%u,%u,%u,%u]", first ? "" : ",", i, (void *)res, (unsigned)vd.ViewDimension,
			(unsigned)vd.Format, td.Width, td.Height, td.MipLevels, td.ArraySize, td.MiscFlags);
		first = 0;
		if (res && !deferred && gfxcap_want_textures() && dim == D3D11_RESOURCE_DIMENSION_TEXTURE2D
				&& !gfxcap_map_get(&g_tex_dumped, (uintptr_t)res, NULL)) {
			char path[MAX_PATH];
			gfxcap_map_put(&g_tex_dumped, (uintptr_t)res, 1);
			sprintf_s(path, MAX_PATH, "%s\\textures\\%p.dds", gfxcap_capture_dir(), (void *)res);
			save_texture2d((ID3D11Texture2D *)res, vd.Format, FALSE, path);
		}
		if (res)
			ID3D11Resource_Release(res);
		ID3D11ShaderResourceView_Release(srvs[i]);
	}
	fputc(']', f);
}

static void repatch(ctx_entry *e);

static void write_state_blob(FILE *f, const char *key, const void *desc, size_t size)
{
	fprintf(f, ",\"%s\":\"%016llx\"", key, (unsigned long long)gfxcap_blob(desc, size));
}

static void record_draw(ID3D11DeviceContext *ctx, const char *call, UINT count, UINT instances, UINT start, INT base)
{
	FILE *f;
	ID3D11VertexShader *vs = NULL;
	ID3D11PixelShader *ps = NULL;
	ID3D11Buffer *cbs[D3D11_COMMONSHADER_CONSTANT_BUFFER_API_SLOT_COUNT];
	ID3D11ShaderResourceView *srvs[32];
	ID3D11RenderTargetView *rtv = NULL;
	ID3D11DepthStencilView *dsv = NULL;
	ID3D11Resource *rt_res = NULL;
	ID3D11BlendState *blend = NULL;
	ID3D11DepthStencilState *depth = NULL;
	ID3D11RasterizerState *raster = NULL;
	ID3D11Buffer *vb = NULL;
	UINT stride = 0, offset = 0, stencil = 0, mask = 0;
	FLOAT factor[4];
	D3D11_PRIMITIVE_TOPOLOGY topo;
	ctx_entry *entry;
	BOOL deferred;
	InterlockedIncrement(&ctx_of(ctx)->calls);
	if (!g_capturing)
		return;
	EnterCriticalSection(&g_lock);
	f = gfxcap_draws();
	if (!g_capturing || !f) {
		LeaveCriticalSection(&g_lock);
		return;
	}
	entry = ctx_of(ctx);
	deferred = entry->deferred;
	ID3D11DeviceContext_OMGetRenderTargets(ctx, 1, &rtv, &dsv);
	if (!deferred)
		set_rt(rtv);
	if (rtv)
		ID3D11RenderTargetView_GetResource(rtv, &rt_res);
	fprintf(f, "{\"d\":%u,\"pass\":%d,\"ctx\":%d,\"call\":\"%s\",\"count\":%u,\"inst\":%u,\"start\":%u,\"base\":%d",
		g_draw_index, deferred ? -1 : (int)g_pass_index, (int)(entry - g_ctxs), call, count, instances, start, base);
	ID3D11DeviceContext_VSGetShader(ctx, &vs, NULL, NULL);
	ID3D11DeviceContext_PSGetShader(ctx, &ps, NULL, NULL);
	fprintf(f, ",\"vs\":\"%016llx\",\"ps\":\"%016llx\"", (unsigned long long)shader_hash(vs), (unsigned long long)shader_hash(ps));
	if (vs) ID3D11VertexShader_Release(vs);
	if (ps) ID3D11PixelShader_Release(ps);
	memset(cbs, 0, sizeof(cbs));
	ID3D11DeviceContext_VSGetConstantBuffers(ctx, 0, 14, cbs);
	write_cbuffers(f, "vcb", ctx, deferred, cbs, 14);
	memset(cbs, 0, sizeof(cbs));
	ID3D11DeviceContext_PSGetConstantBuffers(ctx, 0, 14, cbs);
	write_cbuffers(f, "pcb", ctx, deferred, cbs, 14);
	memset(srvs, 0, sizeof(srvs));
	ID3D11DeviceContext_PSGetShaderResources(ctx, 0, 32, srvs);
	write_srvs(f, "ptex", deferred, srvs, 32);
	memset(srvs, 0, sizeof(srvs));
	ID3D11DeviceContext_VSGetShaderResources(ctx, 0, 16, srvs);
	write_srvs(f, "vtex", deferred, srvs, 16);
	ID3D11DeviceContext_OMGetBlendState(ctx, &blend, factor, &mask);
	if (blend) {
		D3D11_BLEND_DESC d;
		ID3D11BlendState_GetDesc(blend, &d);
		write_state_blob(f, "blend", &d, sizeof(d));
		ID3D11BlendState_Release(blend);
	}
	ID3D11DeviceContext_OMGetDepthStencilState(ctx, &depth, &stencil);
	if (depth) {
		D3D11_DEPTH_STENCIL_DESC d;
		ID3D11DepthStencilState_GetDesc(depth, &d);
		write_state_blob(f, "depth", &d, sizeof(d));
		ID3D11DepthStencilState_Release(depth);
	}
	ID3D11DeviceContext_RSGetState(ctx, &raster);
	if (raster) {
		D3D11_RASTERIZER_DESC d;
		ID3D11RasterizerState_GetDesc(raster, &d);
		write_state_blob(f, "raster", &d, sizeof(d));
		ID3D11RasterizerState_Release(raster);
	}
	ID3D11DeviceContext_IAGetPrimitiveTopology(ctx, &topo);
	ID3D11DeviceContext_IAGetVertexBuffers(ctx, 0, 1, &vb, &stride, &offset);
	if (!deferred)
		write_vertices(f, ctx, vb, stride, offset, call, count, start, base);
	fprintf(f, ",\"topo\":%u,\"vb\":[\"%p\",%u,%u],\"rt\":\"%p\",\"rtfmt\":%u,\"ds\":\"%p\"}\n", (unsigned)topo, (void *)vb,
		stride, offset, (void *)rt_res, (unsigned)(deferred ? 0 : g_rt_format), (void *)dsv);
	if (vb) ID3D11Buffer_Release(vb);
	if (rt_res) ID3D11Resource_Release(rt_res);
	if (rtv) ID3D11RenderTargetView_Release(rtv);
	if (dsv) ID3D11DepthStencilView_Release(dsv);
	g_draw_index++;
	if (!deferred)
		g_draws_in_pass++;
	/* Our own read-backs through the immediate context make the runtime rewrite its table: without this the
	   rest of a capture frame went round the hooks (BO2: ~7,400 draws a frame, a few hundred recorded). */
	repatch(entry);
	if (deferred)
		repatch(&g_ctxs[0]);
	LeaveCriticalSection(&g_lock);
}

/* ---- hooks --------------------------------------------------------------------------------------- */
static void repatch(ctx_entry *e);

static HRESULT STDMETHODCALLTYPE h_CreateVertexShader(ID3D11Device *dev, const void *code, SIZE_T size, ID3D11ClassLinkage *link,
                                                      ID3D11VertexShader **out)
{
	HRESULT hr = o_CreateVertexShader(dev, code, size, link, out);
	if (SUCCEEDED(hr) && out && *out) {
		EnterCriticalSection(&g_lock);
		gfxcap_map_put(&g_shader_hash, (uintptr_t)*out, gfxcap_save_shader(code, size));
		LeaveCriticalSection(&g_lock);
	}
	return hr;
}

static HRESULT STDMETHODCALLTYPE h_CreatePixelShader(ID3D11Device *dev, const void *code, SIZE_T size, ID3D11ClassLinkage *link,
                                                     ID3D11PixelShader **out)
{
	HRESULT hr = o_CreatePixelShader(dev, code, size, link, out);
	if (SUCCEEDED(hr) && out && *out) {
		EnterCriticalSection(&g_lock);
		gfxcap_map_put(&g_shader_hash, (uintptr_t)*out, gfxcap_save_shader(code, size));
		LeaveCriticalSection(&g_lock);
	}
	return hr;
}

static void STDMETHODCALLTYPE h_Draw(ID3D11DeviceContext *ctx, UINT count, UINT start)
{
	record_draw(ctx, "Draw", count, 1, start, 0);
	O(ctx)->Draw(ctx, count, start);
}

static void STDMETHODCALLTYPE h_DrawIndexed(ID3D11DeviceContext *ctx, UINT count, UINT start, INT base)
{
	record_draw(ctx, "DrawIndexed", count, 1, start, base);
	O(ctx)->DrawIndexed(ctx, count, start, base);
}

static void STDMETHODCALLTYPE h_DrawInstanced(ID3D11DeviceContext *ctx, UINT count, UINT inst, UINT start, UINT start_inst)
{
	record_draw(ctx, "DrawInstanced", count, inst, start, (INT)start_inst);
	O(ctx)->DrawInstanced(ctx, count, inst, start, start_inst);
}

static void STDMETHODCALLTYPE h_DrawIndexedInstanced(ID3D11DeviceContext *ctx, UINT count, UINT inst, UINT start, INT base,
                                                     UINT start_inst)
{
	record_draw(ctx, "DrawIndexedInstanced", count, inst, start, base);
	O(ctx)->DrawIndexedInstanced(ctx, count, inst, start, base, start_inst);
}

static void STDMETHODCALLTYPE h_OMSetRenderTargets(ID3D11DeviceContext *ctx, UINT n, ID3D11RenderTargetView *const *rtvs,
                                                   ID3D11DepthStencilView *dsv)
{
	if (g_capturing) {
		EnterCriticalSection(&g_lock);
		if (ctx == g_ctx) {
			set_rt(n && rtvs ? rtvs[0] : NULL);
			repatch(&g_ctxs[0]);   /* a pass dump reads back through this context */
		} else if (n && rtvs) {
			note_deferred_rt(rtvs[0]);
		}
		LeaveCriticalSection(&g_lock);
	}
	O(ctx)->OMSetRenderTargets(ctx, n, rtvs, dsv);
}

static void STDMETHODCALLTYPE h_OMSetRenderTargetsAndUnorderedAccessViews(ID3D11DeviceContext *ctx, UINT n,
	ID3D11RenderTargetView *const *rtvs, ID3D11DepthStencilView *dsv, UINT uav_start, UINT uav_n,
	ID3D11UnorderedAccessView *const *uavs, const UINT *counts)
{
	if (g_capturing && n != D3D11_KEEP_RENDER_TARGETS_AND_DEPTH_STENCIL) {
		EnterCriticalSection(&g_lock);
		if (ctx == g_ctx) {
			set_rt(n && rtvs ? rtvs[0] : NULL);
			repatch(&g_ctxs[0]);   /* a pass dump reads back through this context */
		} else if (n && rtvs) {
			note_deferred_rt(rtvs[0]);
		}
		LeaveCriticalSection(&g_lock);
	}
	O(ctx)->OMSetRenderTargetsAndUnorderedAccessViews(ctx, n, rtvs, dsv, uav_start, uav_n, uavs, counts);
}

static void STDMETHODCALLTYPE h_ClearRenderTargetView(ID3D11DeviceContext *ctx, ID3D11RenderTargetView *rtv, const FLOAT color[4])
{
	if (g_capturing) {
		EnterCriticalSection(&g_lock);
		if (gfxcap_draws())
			fprintf(gfxcap_draws(), "{\"clear\":%u,\"pass\":%u,\"ctx\":%d,\"rtv\":\"%p\",\"color\":[%g,%g,%g,%g]}\n", g_draw_index,
				g_pass_index, (int)(ctx_of(ctx) - g_ctxs), (void *)rtv, color[0], color[1], color[2], color[3]);
		LeaveCriticalSection(&g_lock);
	}
	O(ctx)->ClearRenderTargetView(ctx, rtv, color);
}

static BOOL is_constant_buffer(ID3D11Resource *res, UINT *size)
{
	D3D11_RESOURCE_DIMENSION dim;
	D3D11_BUFFER_DESC desc;
	ID3D11Resource_GetType(res, &dim);
	if (dim != D3D11_RESOURCE_DIMENSION_BUFFER)
		return FALSE;
	ID3D11Buffer_GetDesc((ID3D11Buffer *)res, &desc);
	*size = desc.ByteWidth;
	return (desc.BindFlags & D3D11_BIND_CONSTANT_BUFFER) != 0;
}

static HRESULT STDMETHODCALLTYPE h_Map(ID3D11DeviceContext *ctx, ID3D11Resource *res, UINT sub, D3D11_MAP type, UINT flags,
                                       D3D11_MAPPED_SUBRESOURCE *mapped)
{
	ctx_entry *e = ctx_of(ctx);
	HRESULT hr = e->orig.Map(ctx, res, sub, type, flags, mapped);
	UINT size;
	if (g_capturing && SUCCEEDED(hr) && mapped && sub == 0 && type != D3D11_MAP_READ && is_constant_buffer(res, &size)) {
		int i;
		for (i = 0; i < 8; i++) {
			if (!e->pending[i].res || e->pending[i].res == res) {
				e->pending[i].res = res;
				e->pending[i].data = mapped->pData;
				e->pending[i].size = size;
				break;
			}
		}
	}
	return hr;
}

static void STDMETHODCALLTYPE h_Unmap(ID3D11DeviceContext *ctx, ID3D11Resource *res, UINT sub)
{
	ctx_entry *e = ctx_of(ctx);
	int i;
	for (i = 0; i < 8; i++) {
		if (e->pending[i].res == res && e->pending[i].data) {
			if (g_capturing) {
				uint64_t id;
				EnterCriticalSection(&g_lock);
				id = gfxcap_blob(e->pending[i].data, e->pending[i].size);
				gfxcap_map_put(&g_cb_shadow, shadow_key(ctx, res), id);
				LeaveCriticalSection(&g_lock);
			}
			e->pending[i].res = NULL;
			e->pending[i].data = NULL;
			break;
		}
	}
	e->orig.Unmap(ctx, res, sub);
}

static HRESULT STDMETHODCALLTYPE h_FinishCommandList(ID3D11DeviceContext *ctx, BOOL restore, ID3D11CommandList **list)
{
	ctx_entry *e = ctx_of(ctx);
	HRESULT hr = e->orig.FinishCommandList(ctx, restore, list);
	repatch(e);
	return hr;
}

static void STDMETHODCALLTYPE h_ExecuteCommandList(ID3D11DeviceContext *ctx, ID3D11CommandList *list, BOOL restore)
{
	ctx_entry *e = ctx_of(ctx);
	if (g_capturing) {
		EnterCriticalSection(&g_lock);
		if (gfxcap_draws())
			fprintf(gfxcap_draws(), "{\"exec\":\"%p\",\"at\":%u,\"pass\":%u}\n", (void *)list, g_draw_index, g_pass_index);
		LeaveCriticalSection(&g_lock);
	}
	e->orig.ExecuteCommandList(ctx, list, restore);
	repatch(e);
}

/* ---- patching ------------------------------------------------------------------------------------ */
/* Whatever the runtime put in a slot since becomes the original, and the hook goes back in. */
#define REPATCH(e, field, hook) do { if ((e)->ctx->lpVtbl->field != (hook)) { \
	(e)->orig.field = (e)->ctx->lpVtbl->field; (e)->ctx->lpVtbl->field = (hook); } } while (0)

static void repatch(ctx_entry *e)
{
	ID3D11DeviceContextVtbl *vt = e->ctx->lpVtbl;
	DWORD old;
	if (vt->Draw == h_Draw && vt->DrawIndexed == h_DrawIndexed && vt->DrawInstanced == h_DrawInstanced
			&& vt->DrawIndexedInstanced == h_DrawIndexedInstanced && vt->OMSetRenderTargets == h_OMSetRenderTargets
			&& vt->OMSetRenderTargetsAndUnorderedAccessViews == h_OMSetRenderTargetsAndUnorderedAccessViews
			&& vt->ClearRenderTargetView == h_ClearRenderTargetView && vt->Map == h_Map && vt->Unmap == h_Unmap
			&& vt->FinishCommandList == h_FinishCommandList && vt->ExecuteCommandList == h_ExecuteCommandList)
		return;
	VirtualProtect(vt, sizeof(*vt), PAGE_EXECUTE_READWRITE, &old);
	REPATCH(e, Draw, h_Draw);
	REPATCH(e, DrawIndexed, h_DrawIndexed);
	REPATCH(e, DrawInstanced, h_DrawInstanced);
	REPATCH(e, DrawIndexedInstanced, h_DrawIndexedInstanced);
	REPATCH(e, OMSetRenderTargets, h_OMSetRenderTargets);
	REPATCH(e, OMSetRenderTargetsAndUnorderedAccessViews, h_OMSetRenderTargetsAndUnorderedAccessViews);
	REPATCH(e, ClearRenderTargetView, h_ClearRenderTargetView);
	REPATCH(e, Map, h_Map);
	REPATCH(e, Unmap, h_Unmap);
	REPATCH(e, FinishCommandList, h_FinishCommandList);
	REPATCH(e, ExecuteCommandList, h_ExecuteCommandList);
	VirtualProtect(vt, sizeof(*vt), old, &old);
}

static void repatch_all(void)
{
	LONG i;
	for (i = 0; i < g_ctx_count; i++)
		repatch(&g_ctxs[i]);
}

static BOOL add_context(ID3D11DeviceContext *ctx, BOOL deferred)
{
	LONG i;
	ctx_entry *e;
	for (i = 0; i < g_ctx_count; i++)
		if (g_ctxs[i].ctx == ctx)
			return FALSE;
	if (g_ctx_count >= MAX_CTX)
		return FALSE;
	e = &g_ctxs[g_ctx_count];
	memset(e, 0, sizeof(*e));
	e->ctx = ctx;
	e->orig = *ctx->lpVtbl;
	e->deferred = deferred;
	InterlockedIncrement(&g_ctx_count);
	repatch(e);
	return TRUE;
}

/* The game's deferred contexts, created before gfxcap was: context objects of its device, found in memory. */
static int find_deferred_contexts(void)
{
	MODULEINFO mi;
	uintptr_t lo, hi, offset, at = 0x10000;
	MEMORY_BASIC_INFORMATION mbi;
	int found = 0;
	if (!g_ctx || !GetModuleInformation(GetCurrentProcess(), g_real_dll, &mi, sizeof(mi)))
		return 0;
	lo = (uintptr_t)mi.lpBaseOfDll;
	hi = lo + mi.SizeOfImage;
	offset = (uintptr_t)g_ctx->lpVtbl - (uintptr_t)g_ctx;
	while (at < 0xFFFE0000 && VirtualQuery((void *)at, &mbi, sizeof(mbi)) == sizeof(mbi)) {
		uintptr_t base = (uintptr_t)mbi.BaseAddress, end = base + mbi.RegionSize;
		if (mbi.State == MEM_COMMIT && mbi.Type == MEM_PRIVATE && (mbi.Protect & (PAGE_READWRITE | PAGE_EXECUTE_READWRITE))
				&& !(mbi.Protect & PAGE_GUARD)) {
			uintptr_t a;
			__try {
				for (a = base; a + 4 <= end; a += 4) {
					ID3D11DeviceContext *c;
					const ID3D11DeviceContextVtbl *t;
					ID3D11Device *dev = NULL;
					if (*(uintptr_t *)a != a + offset || a == (uintptr_t)g_ctx)
						continue;
					t = (const ID3D11DeviceContextVtbl *)(a + offset);
					if ((uintptr_t)t->GetType < lo || (uintptr_t)t->GetType >= hi || (uintptr_t)t->GetDevice < lo
							|| (uintptr_t)t->GetDevice >= hi || (uintptr_t)t->FinishCommandList < lo
							|| (uintptr_t)t->FinishCommandList >= hi)
						continue;
					c = (ID3D11DeviceContext *)a;
					if (t->GetType(c) != D3D11_DEVICE_CONTEXT_DEFERRED)
						continue;
					t->GetDevice(c, &dev);
					if (dev)
						ID3D11Device_Release(dev);
					if (dev != g_device)
						continue;
					if (add_context(c, TRUE))
						found++;
				}
			} __except (EXCEPTION_EXECUTE_HANDLER) {
				/* the region changed while being read */
			}
		}
		if (end <= at)
			break;
		at = end;
	}
	return found;
}

static void patch_device(void)
{
	ID3D11DeviceVtbl *dvt;
	DWORD old;
	if (!g_device)
		return;
	dvt = g_device->lpVtbl;
	if (dvt->CreateVertexShader == h_CreateVertexShader && dvt->CreatePixelShader == h_CreatePixelShader)
		return;
	VirtualProtect(dvt, sizeof(*dvt), PAGE_EXECUTE_READWRITE, &old);
	if (dvt->CreateVertexShader != h_CreateVertexShader) {
		o_CreateVertexShader = dvt->CreateVertexShader;
		dvt->CreateVertexShader = h_CreateVertexShader;
	}
	if (dvt->CreatePixelShader != h_CreatePixelShader) {
		o_CreatePixelShader = dvt->CreatePixelShader;
		dvt->CreatePixelShader = h_CreatePixelShader;
	}
	VirtualProtect(dvt, sizeof(*dvt), old, &old);
}

static void hook_present_via_dummy(ID3D11Device *dev);

static void hook_device(ID3D11Device *dev, ID3D11DeviceContext *ctx, BOOL dummy_present)
{
	int deferred;
	if (!ctx)
		ID3D11Device_GetImmediateContext(dev, &ctx);
	else
		ID3D11DeviceContext_AddRef(ctx);
	g_device = dev;
	g_ctx = ctx;   /* kept for the process's life */
	add_context(ctx, FALSE);
	patch_device();
	deferred = find_deferred_contexts();
	if (dummy_present)
		hook_present_via_dummy(dev);
	gfxcap_log("device hooked (present %s): immediate context %p, %d deferred context(s)", o_Present ? "hooked" : "NOT hooked",
		(void *)ctx, deferred);
}

/* ---- frames -------------------------------------------------------------------------------------- */
static HRESULT STDMETHODCALLTYPE present_frame(IDXGISwapChain *sc, UINT sync, UINT flags)
{
	if (!g_device) {
		/* Injected: the game's device is the swap chain's. */
		ID3D11Device *dev = NULL;
		if (SUCCEEDED(IDXGISwapChain_GetDevice(sc, &IID_ID3D11Device, (void **)&dev)) && dev) {
			hook_device(dev, NULL, FALSE);
			ID3D11Device_Release(dev);
			gfxcap_log("first Present seen: the game's device is hooked, capturing is live");
		}
	}
	if (g_capturing) {
		ID3D11Texture2D *back = NULL;
		char path[MAX_PATH];
		EnterCriticalSection(&g_lock);
		dump_pass("present");
		{
			int i;
			for (i = 0; i < g_late_count; i++) {
				D3D11_BUFFER_DESC desc;
				ID3D11Buffer_GetDesc(g_late[i], &desc);
				fprintf(gfxcap_draws(), "{\"late\":\"%p\",\"blob\":\"%016llx\",\"size\":%u}\n", (void *)g_late[i],
					(unsigned long long)read_buffer(g_late[i], desc.ByteWidth), desc.ByteWidth);
				ID3D11Buffer_Release(g_late[i]);
			}
			g_late_count = 0;
			gfxcap_map_clear(&g_late_seen);
		}
		{
			/* What the command lists drew into, as the frame left it. */
			int i;
			for (i = 0; i < g_drt_count; i++) {
				D3D11_RESOURCE_DIMENSION dim;
				D3D11_TEXTURE2D_DESC td;
				memset(&td, 0, sizeof(td));
				ID3D11Resource_GetType(g_drt[i].res, &dim);
				if (dim == D3D11_RESOURCE_DIMENSION_TEXTURE2D) {
					ID3D11Texture2D_GetDesc((ID3D11Texture2D *)g_drt[i].res, &td);
					sprintf_s(path, MAX_PATH, "%s\\passes\\deferred_%02d.dds", gfxcap_capture_dir(), i);
					save_texture2d((ID3D11Texture2D *)g_drt[i].res, g_drt[i].fmt, TRUE, path);
				}
				fprintf(gfxcap_draws(), "{\"rtdump\":%d,\"file\":\"passes/deferred_%02d.dds\",\"rt\":\"%p\",\"fmt\":%u,\"w\":%u,\"h\":%u}\n",
					i, i, (void *)g_drt[i].res, (unsigned)g_drt[i].fmt, td.Width, td.Height);
				ID3D11Resource_Release(g_drt[i].res);
			}
			g_drt_count = 0;
		}
		{
			LONG i;
			for (i = 0; i < g_ctx_count; i++) {
				const ID3D11DeviceContextVtbl *vt = g_ctxs[i].ctx->lpVtbl;
				gfxcap_log("context %ld (%s) %p: %ld draws through the hooks; table %p draw %s drawindexed %s", i,
					g_ctxs[i].deferred ? "deferred" : "immediate", (void *)g_ctxs[i].ctx, g_ctxs[i].calls, (void *)vt,
					vt->Draw == h_Draw ? "hooked" : "LOST", vt->DrawIndexed == h_DrawIndexed ? "hooked" : "LOST");
				g_ctxs[i].calls = 0;
			}
		}
		if (SUCCEEDED(IDXGISwapChain_GetBuffer(sc, 0, &IID_ID3D11Texture2D, (void **)&back)) && back) {
			sprintf_s(path, MAX_PATH, "%s\\final.dds", gfxcap_capture_dir());
			save_texture2d(back, DXGI_FORMAT_UNKNOWN, TRUE, path);
			ID3D11Texture2D_Release(back);
		}
		g_capturing = FALSE;
		gfxcap_end_capture();
		LeaveCriticalSection(&g_lock);
	}
	if (g_capture_next && g_ctx) {
		int more;
		g_capture_next = FALSE;
		more = find_deferred_contexts();   /* any made since */
		EnterCriticalSection(&g_lock);
		if (gfxcap_begin_capture()) {
			ID3D11RenderTargetView *rtv = NULL;
			fprintf(gfxcap_draws(), "{\"game\":\"t6\",\"api\":\"d3d11\",\"textures\":%d,\"contexts\":%ld,\"new_contexts\":%d}\n",
				gfxcap_want_textures(), g_ctx_count, more);
			g_draw_index = g_pass_index = g_draws_in_pass = 0;
			g_rt = NULL;
			gfxcap_map_clear(&g_tex_dumped);
			gfxcap_map_clear(&g_cb_shadow);
			g_capturing = TRUE;
			ID3D11DeviceContext_OMGetRenderTargets(g_ctx, 1, &rtv, NULL);
			set_rt(rtv);
			if (rtv)
				ID3D11RenderTargetView_Release(rtv);
		}
		LeaveCriticalSection(&g_lock);
	}
	if (gfxcap_hotkey())
		g_capture_next = TRUE;
	return o_Present(sc, sync, flags);
}

/* DXGI's own Present re-enters through the (patched) vtable: one frame is the outermost call. */
static HRESULT STDMETHODCALLTYPE h_Present(IDXGISwapChain *sc, UINT sync, UINT flags)
{
	static LONG depth;
	HRESULT hr;
	if (InterlockedIncrement(&depth) > 1) {
		hr = o_Present(sc, sync, flags);
		InterlockedDecrement(&depth);
		return hr;
	}
	hr = present_frame(sc, sync, flags);
	patch_device();
	repatch_all();
	InterlockedDecrement(&depth);
	return hr;
}

static void hook_swapchain(IDXGISwapChain *sc)
{
	IDXGISwapChainVtbl *vt = sc->lpVtbl;
	DWORD old;
	if (vt->Present == h_Present)
		return;
	VirtualProtect(vt, sizeof(*vt), PAGE_EXECUTE_READWRITE, &old);
	o_Present = vt->Present;
	vt->Present = h_Present;
	VirtualProtect(vt, sizeof(*vt), old, &old);
}

/* The swap chain class's Present, from a throwaway 1x1 swap chain on a hidden window: every swap chain of the
   class shares one vtable. */
static void hook_present_via_dummy(ID3D11Device *dev)
{
	IDXGIDevice *dxgi = NULL;
	IDXGIAdapter *adapter = NULL;
	IDXGIFactory *factory = NULL;
	IDXGISwapChain *sc = NULL;
	DXGI_SWAP_CHAIN_DESC desc;
	HWND wnd = CreateWindowExA(0, "STATIC", "gfxcap", WS_POPUP, 0, 0, 1, 1, NULL, NULL, NULL, NULL);
	if (!wnd)
		return;
	if (SUCCEEDED(ID3D11Device_QueryInterface(dev, &IID_IDXGIDevice, (void **)&dxgi))
			&& SUCCEEDED(IDXGIDevice_GetAdapter(dxgi, &adapter))
			&& SUCCEEDED(IDXGIAdapter_GetParent(adapter, &IID_IDXGIFactory, (void **)&factory))) {
		memset(&desc, 0, sizeof(desc));
		desc.BufferDesc.Width = 1;
		desc.BufferDesc.Height = 1;
		desc.BufferDesc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
		desc.SampleDesc.Count = 1;
		desc.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
		desc.BufferCount = 1;
		desc.OutputWindow = wnd;
		desc.Windowed = TRUE;
		desc.SwapEffect = DXGI_SWAP_EFFECT_DISCARD;
		if (SUCCEEDED(IDXGIFactory_CreateSwapChain(factory, (IUnknown *)dev, &desc, &sc)) && sc) {
			hook_swapchain(sc);
			IDXGISwapChain_Release(sc);
		}
	}
	if (factory) IDXGIFactory_Release(factory);
	if (adapter) IDXGIAdapter_Release(adapter);
	if (dxgi) IDXGIDevice_Release(dxgi);
	DestroyWindow(wnd);
}

/* ---- exports ------------------------------------------------------------------------------------- */
HRESULT WINAPI cap_D3D11CreateDevice(IDXGIAdapter *adapter, D3D_DRIVER_TYPE type, HMODULE sw, UINT flags,
	const D3D_FEATURE_LEVEL *levels, UINT n, UINT sdk, ID3D11Device **dev, D3D_FEATURE_LEVEL *level,
	ID3D11DeviceContext **ctx)
{
	HRESULT hr = real_CreateDevice(adapter, type, sw, flags, levels, n, sdk, dev, level, ctx);
	if (SUCCEEDED(hr) && g_active && dev && *dev && !g_device)
		hook_device(*dev, ctx ? *ctx : NULL, TRUE);
	return hr;
}

HRESULT WINAPI cap_D3D11CreateDeviceAndSwapChain(IDXGIAdapter *adapter, D3D_DRIVER_TYPE type, HMODULE sw, UINT flags,
	const D3D_FEATURE_LEVEL *levels, UINT n, UINT sdk, const DXGI_SWAP_CHAIN_DESC *desc, IDXGISwapChain **sc,
	ID3D11Device **dev, D3D_FEATURE_LEVEL *level, ID3D11DeviceContext **ctx)
{
	HRESULT hr = real_CreateDeviceAndSwapChain(adapter, type, sw, flags, levels, n, sdk, desc, sc, dev, level, ctx);
	if (SUCCEEDED(hr) && g_active && dev && *dev && !g_device) {
		hook_device(*dev, ctx ? *ctx : NULL, TRUE);
		if (sc && *sc)
			hook_swapchain(*sc);
	}
	return hr;
}

#ifdef GFXCAP_INJECT
/* Injected into a game already running: a throwaway device's swap chain gives the swap chain class's Present;
   the game's device is taken from its swap chain on its first Present (present_frame). Injected at the menu, so
   the map's shaders are still created afterwards and named. */
static DWORD WINAPI inject_install(LPVOID unused)
{
	ID3D11Device *dev = NULL;
	ID3D11DeviceContext *ctx = NULL;
	HRESULT hr;
	(void)unused;
	hr = real_CreateDevice ? real_CreateDevice(NULL, D3D_DRIVER_TYPE_HARDWARE, NULL, 0, NULL, 0, D3D11_SDK_VERSION,
		&dev, NULL, &ctx) : E_FAIL;
	if (SUCCEEDED(hr) && dev) {
		hook_present_via_dummy(dev);
		if (ctx)
			ID3D11DeviceContext_Release(ctx);
		ID3D11Device_Release(dev);
	}
	gfxcap_log("inject: swap chain Present %s (0x%lx); waiting for the game's next frame",
		o_Present ? "hooked" : "NOT hooked", hr);
	return 0;
}

BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID reserved)
{
	(void)reserved;
	if (reason == DLL_PROCESS_ATTACH) {
		DisableThreadLibraryCalls(inst);
		InitializeCriticalSection(&g_lock);
		g_real_dll = GetModuleHandleW(L"d3d11.dll");
		if (!g_real_dll)
			return FALSE;
		real_CreateDevice = (create_device_fn)GetProcAddress(g_real_dll, "D3D11CreateDevice");
		g_active = TRUE;
		gfxcap_set_game("t6");
		gfxcap_log("gfxcap d3d11 injected");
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
		InitializeCriticalSection(&g_lock);
		g_real_dll = gfxcap_load_real(L"d3d11.dll");
		if (!g_real_dll)
			return FALSE;
		gfxcap_resolve_exports(g_real_dll);
		real_CreateDevice = (create_device_fn)GetProcAddress(g_real_dll, "D3D11CreateDevice");
		real_CreateDeviceAndSwapChain = (create_device_sc_fn)GetProcAddress(g_real_dll, "D3D11CreateDeviceAndSwapChain");
		g_active = gfxcap_active_process();
		if (g_active) {
			gfxcap_set_game("t6");
			gfxcap_log("gfxcap d3d11 loaded");
		}
	}
	return TRUE;
}
#endif
