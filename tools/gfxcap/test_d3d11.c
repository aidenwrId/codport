/* Offline self-test for the d3d11 proxy: GFXCAP_FORCE=1 GFXCAP_AUTO=2 test_d3d11.exe <path to bin\d3d11.dll> */
#define CINTERFACE
#define COBJMACROS
#include <windows.h>
#include <stdio.h>
#include <d3d11.h>
#include <d3dcompiler.h>

static const char VS[] = "cbuffer c : register(b0) { float4 offset; };"
	"float4 main(uint id : SV_VertexID) : SV_Position { float2 p = float2(id == 1 ? 0 : (id == 0 ? -1 : 1), id == 1 ? 1 : -1); return float4(p + offset.xy, 0.5, 1); }";
static const char PS[] = "cbuffer c : register(b1) { float4 col; }; Texture2D t : register(t0); SamplerState s : register(s0);"
	"float4 main(float4 p : SV_Position) : SV_Target { return col * t.Sample(s, p.xy / 64); }";

static ID3DBlob *compile(const char *src, const char *target)
{
	ID3DBlob *code = NULL, *err = NULL;
	if (FAILED(D3DCompile(src, strlen(src), NULL, NULL, NULL, "main", target, 0, 0, &code, &err))) {
		printf("compile %s failed: %s\n", target, err ? (char *)ID3D10Blob_GetBufferPointer(err) : "?");
		exit(1);
	}
	return code;
}

int main(int argc, char **argv)
{
	HMODULE proxy = LoadLibraryA(argv[1]);
	PFN_D3D11_CREATE_DEVICE_AND_SWAP_CHAIN create;
	DXGI_SWAP_CHAIN_DESC sd;
	IDXGISwapChain *sc;
	ID3D11Device *dev;
	ID3D11DeviceContext *ctx;
	ID3D11VertexShader *vs;
	ID3D11PixelShader *ps;
	ID3D11Buffer *cb0, *cb1;
	ID3D11Texture2D *back, *tex, *rt_tex;
	ID3D11RenderTargetView *back_rtv, *rt_rtv;
	ID3D11ShaderResourceView *srv, *rt_srv;
	D3D11_BUFFER_DESC bd;
	D3D11_TEXTURE2D_DESC td;
	D3D11_SUBRESOURCE_DATA init;
	D3D11_VIEWPORT vp = { 0, 0, 64, 64, 0, 1 };
	ID3DBlob *code;
	float offset[4] = { 0.1f, 0, 0, 0 }, col[4] = { 0.25f, 0.5f, 0.75f, 1 }, clear[4] = { 0, 0, 0, 1 };
	DWORD pixels[16];
	int frame, i;
	HWND wnd = CreateWindowExA(0, "STATIC", "t", WS_POPUP, 0, 0, 64, 64, NULL, NULL, NULL, NULL);
	if (!proxy) { printf("load failed %lu\n", GetLastError()); return 1; }
	create = (PFN_D3D11_CREATE_DEVICE_AND_SWAP_CHAIN)GetProcAddress(proxy, "D3D11CreateDeviceAndSwapChain");
	memset(&sd, 0, sizeof(sd));
	sd.BufferDesc.Width = 64;
	sd.BufferDesc.Height = 64;
	sd.BufferDesc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
	sd.SampleDesc.Count = 1;
	sd.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
	sd.BufferCount = 1;
	sd.OutputWindow = wnd;
	sd.Windowed = TRUE;
	if (FAILED(create(NULL, D3D_DRIVER_TYPE_HARDWARE, NULL, 0, NULL, 0, D3D11_SDK_VERSION, &sd, &sc, &dev, NULL, &ctx))) {
		printf("create failed\n");
		return 1;
	}
	code = compile(VS, "vs_4_0");
	ID3D11Device_CreateVertexShader(dev, ID3D10Blob_GetBufferPointer(code), ID3D10Blob_GetBufferSize(code), NULL, &vs);
	code = compile(PS, "ps_4_0");
	ID3D11Device_CreatePixelShader(dev, ID3D10Blob_GetBufferPointer(code), ID3D10Blob_GetBufferSize(code), NULL, &ps);
	memset(&bd, 0, sizeof(bd));
	bd.ByteWidth = 16;
	bd.Usage = D3D11_USAGE_DYNAMIC;
	bd.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
	bd.CPUAccessFlags = D3D11_CPU_ACCESS_WRITE;
	init.pSysMem = offset; init.SysMemPitch = 0; init.SysMemSlicePitch = 0;
	ID3D11Device_CreateBuffer(dev, &bd, &init, &cb0);
	bd.Usage = D3D11_USAGE_DEFAULT;
	bd.CPUAccessFlags = 0;
	init.pSysMem = col;
	ID3D11Device_CreateBuffer(dev, &bd, &init, &cb1);
	for (i = 0; i < 16; i++) pixels[i] = 0xff808080;
	memset(&td, 0, sizeof(td));
	td.Width = td.Height = 4; td.MipLevels = td.ArraySize = 1; td.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
	td.SampleDesc.Count = 1; td.Usage = D3D11_USAGE_DEFAULT; td.BindFlags = D3D11_BIND_SHADER_RESOURCE;
	init.pSysMem = pixels; init.SysMemPitch = 16;
	ID3D11Device_CreateTexture2D(dev, &td, &init, &tex);
	ID3D11Device_CreateShaderResourceView(dev, (ID3D11Resource *)tex, NULL, &srv);
	td.Width = td.Height = 32; td.Format = DXGI_FORMAT_R16G16B16A16_FLOAT;
	td.BindFlags = D3D11_BIND_SHADER_RESOURCE | D3D11_BIND_RENDER_TARGET;
	ID3D11Device_CreateTexture2D(dev, &td, NULL, &rt_tex);
	ID3D11Device_CreateRenderTargetView(dev, (ID3D11Resource *)rt_tex, NULL, &rt_rtv);
	ID3D11Device_CreateShaderResourceView(dev, (ID3D11Resource *)rt_tex, NULL, &rt_srv);
	IDXGISwapChain_GetBuffer(sc, 0, &IID_ID3D11Texture2D, (void **)&back);
	ID3D11Device_CreateRenderTargetView(dev, (ID3D11Resource *)back, NULL, &back_rtv);
	printf("test ctx %p vtbl %p draw %p\n", (void *)ctx, (void *)ctx->lpVtbl, (void *)ctx->lpVtbl->Draw);
	for (frame = 0; frame < (argc > 2 ? 300 : 5); frame++) {
		if (argc > 2) Sleep(10);   /* a long run, for injecting into */
		ID3D11ShaderResourceView *none = NULL;
		ID3D11DeviceContext_RSSetViewports(ctx, 1, &vp);
		ID3D11DeviceContext_IASetPrimitiveTopology(ctx, D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
		ID3D11DeviceContext_VSSetShader(ctx, vs, NULL, 0);
		ID3D11DeviceContext_PSSetShader(ctx, ps, NULL, 0);
		ID3D11DeviceContext_VSSetConstantBuffers(ctx, 0, 1, &cb0);
		ID3D11DeviceContext_PSSetConstantBuffers(ctx, 1, 1, &cb1);
		ID3D11DeviceContext_PSSetShaderResources(ctx, 0, 1, &none);
		ID3D11DeviceContext_OMSetRenderTargets(ctx, 1, &rt_rtv, NULL);
		ID3D11DeviceContext_ClearRenderTargetView(ctx, rt_rtv, clear);
		ID3D11DeviceContext_PSSetShaderResources(ctx, 0, 1, &srv);
		ID3D11DeviceContext_Draw(ctx, 3, 0);
		{
			/* Black Ops II's way: a deferred context maps its constants, draws, finishes a command list, and the
			   immediate context replays it. */
			static ID3D11DeviceContext *def;
			ID3D11CommandList *list = NULL;
			D3D11_MAPPED_SUBRESOURCE m;
			float deferred_offset[4] = { 0.3f, 0.0f, 0.0f, 0.0f };
			if (!def)
				ID3D11Device_CreateDeferredContext(dev, 0, &def);
			ID3D11DeviceContext_RSSetViewports(def, 1, &vp);
			ID3D11DeviceContext_IASetPrimitiveTopology(def, D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
			ID3D11DeviceContext_VSSetShader(def, vs, NULL, 0);
			ID3D11DeviceContext_PSSetShader(def, ps, NULL, 0);
			if (SUCCEEDED(ID3D11DeviceContext_Map(def, (ID3D11Resource *)cb0, 0, D3D11_MAP_WRITE_DISCARD, 0, &m))) {
				memcpy(m.pData, deferred_offset, 16);
				ID3D11DeviceContext_Unmap(def, (ID3D11Resource *)cb0, 0);
			}
			ID3D11DeviceContext_VSSetConstantBuffers(def, 0, 1, &cb0);
			ID3D11DeviceContext_PSSetConstantBuffers(def, 1, 1, &cb1);
			ID3D11DeviceContext_PSSetShaderResources(def, 0, 1, &srv);
			ID3D11DeviceContext_OMSetRenderTargets(def, 1, &rt_rtv, NULL);
			ID3D11DeviceContext_Draw(def, 3, 0);
			ID3D11DeviceContext_FinishCommandList(def, FALSE, &list);
			ID3D11DeviceContext_ExecuteCommandList(ctx, list, TRUE);
			ID3D11CommandList_Release(list);
		}
		ID3D11DeviceContext_OMSetRenderTargets(ctx, 1, &back_rtv, NULL);
		ID3D11DeviceContext_PSSetShaderResources(ctx, 0, 1, &rt_srv);
		ID3D11DeviceContext_Draw(ctx, 3, 0);
		IDXGISwapChain_Present(sc, 0, 0);
	}
	printf("ok\n");
	return 0;
}
