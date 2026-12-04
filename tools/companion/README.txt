codport map-enabler mod
=======================

Plutonium refuses to load any custom map unless a mod is active -- it reports
"a mod is needed for custom maps". This is a Plutonium rule and applies to every
custom map, not just ported ones.

This is the smallest valid Black Ops II mod that satisfies it: one stub rawfile
and nothing else. It exists purely so `fs_game` can point at something, which
unlocks custom map loading.

Installed by Install-ToPlutonium.ps1 as:

    mods\codport_maps\mod.ff

One companion mod serves every map codport installs -- there is no need for one
per map.

Built with the world-capable OpenAssetTools Linker (see ../oat-world/).
