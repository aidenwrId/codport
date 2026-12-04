gsc-tool -- GSC compiler/decompiler (used here to compile Black Ops II scripts)
==============================================================================

  https://github.com/xensik/gsc-tool
  author   xensik
  version  1.4.10.333

Licence: GNU GPL v3 -- see LICENSE-gsc-tool.txt.

codport invokes gsc-tool as a separate executable and links against none of its
code, so the GPL applies to this binary and not to codport. Source for this
build is available at the URL above. The same arrangement is used for the
OpenAssetTools binaries in tools/oat-world/.


Why it is required, not optional
--------------------------------

Black Ops II does not read script *source* out of a fastfile. Dumping any stock
map shows its scripts listed as

    script, maps/mp/mp_hijacked.gsc

and the file behind that entry begins with the bytes 80 47 53 43 ("\x80GSC") --
compiled T6 bytecode. The `rawfile` asset type carries .vision files, configs
and similar verbatim data; the script engine never reads it.

That makes the mistake silent. A .gsc listed as a rawfile links cleanly, ships
in the fastfile, and shows up in a dump -- but at map load every function in it
reports as

    Unresolved external : "main" with 0 parameters
    in "maps/mp/<map>_fx.gsc" at line 1

which reads like a missing function and actually means a missing file.

Without gsc-tool there is no way to produce that bytecode, so there is no way
to ship a working script. codport reports this as a fatal finding rather than
building a map that cannot load.


How codport drives it
---------------------

    gsc-tool -m comp -g t6 -s pc -i <server|client> -w <stage> <stage>

Two details matter:

  * Output is written to <cwd>/compiled/t6/, not next to the input. Given a
    directory gsc-tool mirrors the input tree; given a single file it flattens
    to the leaf name. A map legitimately contains both maps/mp/x_fx.gsc and
    maps/mp/createfx/x_fx.gsc, so flattening would collide them -- codport
    stages each script in its own directory tree to keep the relative path and
    to attribute any syntax error to exactly one file.

  * `-i client` is required for .csc. Client scripts are a separate instance
    with their own builtin table.
