"""
The marks Black Ops II's bullet impacts leave on world surfaces, and the ported copies that replace them.

Bullet holes are not the map's: the engine reads the impact table from the shared zones
(CG_RegisterImpactEffects_FastFile, DB_FindXAssetHeader(ASSET_TYPE_IMPACT_FX)), and its effects mark the
world with stock materials drawn by stock world sets (`wc_lit_sm_*`). Those read the surface's lightmap
as Black Ops II lays it out. A map whose world is drawn with Black Ops' own shaders carries its lightmap
in Black Ops' layout instead (codport.convert.lightmap_t5, pack_bo1_lightmaps: the three images as their
own bytes), so every stock mark on it sampled packed words as colour -- magenta bullet holes over the
whole of zombie_coast (v137).

A material in the map zone with a stock material's name replaces the stock one in place
(DB_LinkXAssetEntry copies the new header over the loaded asset, so the stock effects' pointers see it;
v133's icon materials proved it in game). Black Ops ships the same marks under the same names, so its own
copies, drawn with its own shaders like the world, go in the map zone: the marks decode the lightmap the
world does and look as they did in Black Ops.

Listed from common_zm's impact effects (every `wc/` mark whose set reads the lightmap); the unlit
`wc/gfx_crater_blacktop_zombies` needs nothing.
"""

from __future__ import annotations

#: Stock world marks whose sets read the lightmap, and the stock set each is drawn with (common_zm): the
#: template a mark is ported against, since the material matcher, not seeing a world surface, picks model sets.
WORLD_MARK_TECHSETS: dict[str, str] = {
    "wc/gfx_bullethit_sand": "wc_lit_sm_b0c0_jj25624z",
    "wc/gfx_crater_blacktop": "wc_lit_sm_b0c0_jj25624z",
    "wc/gfx_crater_dirt": "wc_lit_sm_b0c0_jj25624z",
    "wc/gfx_impact_asphalt01": "wc_lit_sm_b0c0n0_73wq744q",
    "wc/gfx_impact_asphalt02": "wc_lit_sm_b0c0n0_73wq744q",
    "wc/gfx_impact_black01": "wc_lit_sm_b0c0_jj25624z",
    "wc/gfx_impact_black02": "wc_lit_sm_b0c0_jj25624z",
    "wc/gfx_impact_blood_spatter01": "wc_lit_sm_b0c0n0s0_w16w6e35",
    "wc/gfx_impact_blood_spatter02": "wc_lit_sm_b0c0n0s0_w16w6e35",
    "wc/gfx_impact_blood_spatter03": "wc_lit_sm_b0c0n0s0_w16w6e35",
    "wc/gfx_impact_concrete01": "wc_lit_sm_b0c0n0_73wq744q",
    "wc/gfx_impact_concrete02": "wc_lit_sm_b0c0n0_73wq744q",
    "wc/gfx_impact_concrete03": "wc_lit_sm_b0c0n0_73wq744q",
    "wc/gfx_impact_fabric": "wc_lit_sm_b0c0n0s0_w16w6e35",
    "wc/gfx_impact_glass01": "wc_lit_sm_b0c0n0s0_w16w6e35",
    "wc/gfx_impact_glass01_riotshield": "wc_lit_sm_b0c0n0s0_w16w6e35",
    "wc/gfx_impact_glass02": "wc_lit_sm_b0c0s0_12947e33",
    "wc/gfx_impact_metal01": "wc_lit_sm_b0c0n0s0_w16w6e35",
    "wc/gfx_impact_metal02": "wc_lit_sm_b0c0n0s0_w16w6e35",
    "wc/gfx_impact_metal03": "wc_lit_sm_b0c0n0s0_w16w6e35",
    "wc/gfx_impact_plaster01": "wc_lit_sm_b0c0n0_73wq744q",
    "wc/gfx_impact_plaster02": "wc_lit_sm_b0c0n0_73wq744q",
    "wc/gfx_impact_wood01": "wc_lit_sm_b0c0n0_73wq744q",
    "wc/gfx_impact_wood02": "wc_lit_sm_b0c0n0_73wq744q",
    "wc/gfx_impact_wood03": "wc_lit_sm_b0c0n0_73wq744q",
}
WORLD_MARKS: tuple[str, ...] = tuple(WORLD_MARK_TECHSETS)

#: Stock marks Black Ops has no copy of, and the sibling of theirs that stands in.
ALIASES: dict[str, str] = {
    "wc/gfx_impact_concrete03": "wc/gfx_impact_concrete02",
    "wc/gfx_impact_glass01_riotshield": "wc/gfx_impact_glass01",
    "wc/gfx_impact_metal01": "wc/gfx_impact_metal02",
}


def source_marks(known_materials: set[str] | dict) -> list[str]:
    """The stock world marks the source holds a copy of (the aliases' siblings included)."""
    known = set(known_materials)
    wanted = {ALIASES.get(m, m) for m in WORLD_MARKS}
    return sorted(m for m in wanted if m in known)


def aliases_for(ported: set[str]) -> dict[str, str]:
    """alias -> ported sibling, for the stock marks with no copy of their own."""
    return {alias: sibling for alias, sibling in ALIASES.items() if sibling in ported and alias not in ported}
