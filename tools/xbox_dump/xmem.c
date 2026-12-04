/*
 * XMemCompress (Xbox 360 LZX) stream decompression, for Python via ctypes.
 * Framing as OpenAssetTools' XChunkProcessorLzxDecompress: each block is either
 *   0xFF <out size:2 BE> <in size:2 BE> <in size bytes> <5-byte suffix>
 * or
 *   <in size:2 BE> <in size bytes>            (out size 0x8000)
 * decoded by the vendored LZX decoder with a 2^window history (T6: 17).
 */
#include <string.h>
#include "lzx.h"

__declspec(dllexport) int xmem_decompress(const unsigned char* in, int inlen, unsigned char* out, int outcap, int window)
{
    struct lzx_state* state = lzx_init(window);
    int ip = 0, op = 0;
    if (!state)
        return -1;
    lzx_reset(state);
    while (ip < inlen)
    {
        int dst, src, suffix;
        unsigned char hi = in[ip++];
        if (hi == 0xFF)
        {
            if (inlen - ip < 4)
                break;
            dst = (in[ip] << 8) | in[ip + 1];
            src = (in[ip + 2] << 8) | in[ip + 3];
            ip += 4;
            suffix = 5;
        }
        else
        {
            if (inlen - ip < 1)
                break;
            dst = 0x8000;
            src = (hi << 8) | in[ip++];
            suffix = 0;
        }
        if (src == 0 || dst == 0)
            break;
        if (ip + src > inlen || op + dst > outcap)
        {
            lzx_teardown(state);
            return -2;
        }
        if (lzx_decompress(state, in + ip, out + op, src, dst) != 0)
        {
            lzx_teardown(state);
            return -3;
        }
        ip += src + suffix;
        op += dst;
    }
    lzx_teardown(state);
    return op;
}
