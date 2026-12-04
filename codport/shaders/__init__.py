"""
Shader extraction, translation and compilation between Black Ops and Black Ops II.

* `d3d` -- Windows' own HLSL compiler and disassembler (d3dcompiler_47.dll) over ctypes.
* `extract` -- a project's shaders from both games, each with its disassembly beside it.
* `sm3` -- a Black Ops (Direct3D 9, shader model 3.0) shader read from its bytecode: the
  constant table (names, registers) and the instructions.
* `translate` -- a shader model 3.0 program as Black Ops II HLSL (shader model 4.0).
* `techset` -- a Black Ops II technique set around a compiled shader, the layout the OAT linker
  loads (techniquesets/<name>.json + shader_bin/<ps|vs>_<name>.cso).
"""
