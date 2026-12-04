/* Offline self-test for the d3d9 proxy: GFXCAP_FORCE=1 GFXCAP_AUTO=2 test_d3d9.exe <path to bin\d3d9.dll> */
#define CINTERFACE
#define COBJMACROS
#include <windows.h>
#include <stdio.h>
#include <d3d9.h>
#include <d3dcompiler.h>

static const char VS[] = "float4x4 m : register(c0); struct O { float4 p : POSITION; float2 uv : TEXCOORD0; };"
	"O main(float4 p : POSITION) { O o; o.p = mul(p, m); o.uv = p.xy; return o; }";
static const char PS[] = "float4 col : register(c3); sampler2D s : register(s0);"
	"float4 main(float2 uv : TEXCOORD0) : COLOR { return col * tex2D(s, uv); }";

static void *compile(const char *src, const char *target, DWORD *size)
{
	ID3DBlob *code = NULL, *err = NULL;
	void *out;
	if (FAILED(D3DCompile(src, strlen(src), NULL, NULL, NULL, "main", target, 0, 0, &code, &err))) {
		printf("compile %s failed: %s\n", target, err ? (char *)ID3D10Blob_GetBufferPointer(err) : "?");
		exit(1);
	}
	*size = (DWORD)ID3D10Blob_GetBufferSize(code);
	out = malloc(*size);
	memcpy(out, ID3D10Blob_GetBufferPointer(code), *size);
	return out;
}

int main(int argc, char **argv)
{
	HMODULE proxy;
	IDirect3D9 *(WINAPI *create)(UINT);
	IDirect3D9 *d3d;
	IDirect3DDevice9 *dev = NULL;
	D3DPRESENT_PARAMETERS pp;
	IDirect3DVertexShader9 *vs;
	IDirect3DPixelShader9 *ps;
	IDirect3DTexture9 *tex, *rt_tex;
	IDirect3DSurface9 *rt, *back;
	D3DLOCKED_RECT lr;
	DWORD size;
	void *code;
	int frame, i;
	float m[16] = { 1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1 }, col[4] = { 0.25f, 0.5f, 0.75f, 1.0f };
	float tri[] = { -1,-1,0.5f,1, 0,1,0.5f,1, 1,-1,0.5f,1 };
	int (WINAPI *begin)(D3DCOLOR, LPCWSTR);
	int (WINAPI *end)(void);
	HWND wnd = CreateWindowExA(0, "STATIC", "t", WS_POPUP | WS_VISIBLE, 0, 0, 64, 64, NULL, NULL, NULL, NULL);
	proxy = LoadLibraryA(argv[1]);
	if (!proxy) { printf("load failed %lu\n", GetLastError()); return 1; }
	create = (IDirect3D9 *(WINAPI *)(UINT))GetProcAddress(proxy, "Direct3DCreate9");
	begin = (int (WINAPI *)(D3DCOLOR, LPCWSTR))GetProcAddress(proxy, "D3DPERF_BeginEvent");
	end = (int (WINAPI *)(void))GetProcAddress(proxy, "D3DPERF_EndEvent");
	d3d = create(D3D_SDK_VERSION);
	memset(&pp, 0, sizeof(pp));
	pp.Windowed = TRUE;
	pp.SwapEffect = D3DSWAPEFFECT_DISCARD;
	pp.BackBufferFormat = D3DFMT_X8R8G8B8;
	pp.BackBufferWidth = 64;
	pp.BackBufferHeight = 64;
	pp.hDeviceWindow = wnd;
	if (FAILED(IDirect3D9_CreateDevice(d3d, 0, D3DDEVTYPE_HAL, wnd, D3DCREATE_HARDWARE_VERTEXPROCESSING | D3DCREATE_PUREDEVICE, &pp, &dev))) {
		printf("CreateDevice failed\n");
		return 1;
	}
	code = compile(VS, "vs_3_0", &size);
	IDirect3DDevice9_CreateVertexShader(dev, code, &vs);
	code = compile(PS, "ps_3_0", &size);
	IDirect3DDevice9_CreatePixelShader(dev, code, &ps);
	IDirect3DDevice9_CreateTexture(dev, 4, 4, 1, 0, D3DFMT_A8R8G8B8, D3DPOOL_MANAGED, &tex, NULL);
	IDirect3DTexture9_LockRect(tex, 0, &lr, NULL, 0);
	for (i = 0; i < 16; i++) ((DWORD *)lr.pBits)[i] = 0xff808080;
	IDirect3DTexture9_UnlockRect(tex, 0);
	IDirect3DDevice9_CreateTexture(dev, 32, 32, 1, D3DUSAGE_RENDERTARGET, D3DFMT_A16B16G16R16F, D3DPOOL_DEFAULT, &rt_tex, NULL);
	IDirect3DTexture9_GetSurfaceLevel(rt_tex, 0, &rt);
	IDirect3DDevice9_GetRenderTarget(dev, 0, &back);
	IDirect3DDevice9_SetFVF(dev, D3DFVF_XYZW);
	for (frame = 0; frame < (argc > 2 ? 300 : 5); frame++) {
		if (argc > 2) Sleep(10);   /* a long run, for injecting into */
		IDirect3DDevice9_BeginScene(dev);
		begin(0, L"scene");
		IDirect3DDevice9_SetRenderTarget(dev, 0, rt);
		IDirect3DDevice9_Clear(dev, 0, NULL, D3DCLEAR_TARGET, 0xff000000, 1.0f, 0);
		IDirect3DDevice9_SetVertexShader(dev, vs);
		IDirect3DDevice9_SetPixelShader(dev, ps);
		IDirect3DDevice9_SetVertexShaderConstantF(dev, 0, m, 4);
		IDirect3DDevice9_SetPixelShaderConstantF(dev, 3, col, 1);
		IDirect3DDevice9_SetTexture(dev, 0, (IDirect3DBaseTexture9 *)tex);
		IDirect3DDevice9_DrawPrimitiveUP(dev, D3DPT_TRIANGLELIST, 1, tri, 16);
		end();
		IDirect3DDevice9_SetRenderTarget(dev, 0, back);
		IDirect3DDevice9_SetTexture(dev, 0, (IDirect3DBaseTexture9 *)rt_tex);
		IDirect3DDevice9_DrawPrimitiveUP(dev, D3DPT_TRIANGLELIST, 1, tri, 16);
		IDirect3DDevice9_EndScene(dev);
		IDirect3DDevice9_Present(dev, NULL, NULL, NULL, NULL);
	}
	printf("ok\n");
	return 0;
}
