"""
Ported zombies maps on the lobby globe (codport/bo2/zm_globe.py).

The zombies lobby lists maps from zm/mapstable.csv and their start locations and modes from
zm/gametypestable.csv (patch_zm.ff); the registry mod carries copies with a row per ported map.
"""

from __future__ import annotations

from codport.bo2.zm_globe import add_to_gametypestable, add_to_mapstable, globe_map

MAPS = """a0,b1,c2,d3,e4,f5,g6,h7,i8,j9,k10,l11,m12,n13,o14,p15,q16,r17,s18,t19
maxnum_map,2,,,,,,,,,,,,,,,,,,
zm_transit,cdc,cia,ZMUI_TRANSIT,menu_zm_map_signpost_transit,0,ZMUI_DESC_MAP_TRANSIT,compass_overlay_map_transit,SMALL,NO,YES,0,ZMUI_CDC_SHORT,ZMUI_CIA_SHORT,faction_cdc,faction_cia,125,46,0,top
zm_tomb,cdc,cia,ZMUI_TOMB,menu_zm_map_signpost_tomb,1,ZMUI_DESC_MAP_TOMB,compass_overlay_map_tomb,SMALL,NO,YES,6,ZMUI_CDC_SHORT,ZMUI_CIA_SHORT,faction_cdc,faction_cia,-11,49,0,top
default,cdc,cia,,,,,,,,,,,,,,,,,
"""

GAMETYPES = """a0,b1,c2,d3,e4,f5,g6,h7,i8,j9,,,,,,,,,,,,,
maxnum_startloc,2,,,,,,,,,,,,,,,,,,,,,
5,0,zm_nuked,nuked,ZMUI_NUKED_STARTLOC_CAPS,ZMUI_NUKED_STARTLOC_DESC,menu_zm_map_nuked_blit_nuked,1,0,0,180,-50,,,,,ZMUI_NUKED_STARTLOC,100,-90,,,,
5,1,zm_tomb,tomb,ZMUI_TOMB_CAPS,ZMUI_TOMB_DESC,menu_zm_map_tomb_blit_tomb,1,0,0,180,-50,tomb,tomb,tomb,tomb,ZMUI_TOMB,100,-90,,,,
startloc_gamemode_map,2,,,,,,,,,,,,,,,,,,,,,
6,0,zm_nuked,nuked,zstandard,2,left,YES,,,,,,,,,,,,,,,
6,1,zm_tomb,tomb,zclassic,6,right,YES,,,,,,,,,,,,,,,
"""


def test_a_map_gets_a_globe_row_before_the_default_and_the_count_follows():
    coast = globe_map("zombie_coast")
    out = add_to_mapstable(MAPS, [coast, coast]).splitlines()
    assert out[1].startswith("maxnum_map,3,")
    row = out[4].split(",")
    assert row[:6] == ["zombie_coast", "cdc", "cia", "ZMUI_ZOMBIE_COAST", "menu_zm_map_signpost_zombie_coast", "2"]
    assert row[11] == "0" and row[16:18] == ["-150", "62"]      # no DLC pack; the Siberian coast
    assert out[5].startswith("default,") and len(row) == 20


def test_its_start_location_and_mode_join_their_sections():
    coast = globe_map("zombie_coast")
    out = add_to_gametypestable(GAMETYPES, [coast]).splitlines()
    assert out[1].startswith("maxnum_startloc,3,")
    assert out[4].startswith("5,2,zombie_coast,coast,ZMUI_ZOMBIE_COAST_STARTLOC_CAPS,")
    assert "menu_zm_map_zombie_coast_blit_coast" in out[4]
    assert out[5].startswith("startloc_gamemode_map,3,")
    assert out[8].startswith("6,2,zombie_coast,coast,zclassic,0,right,YES")
    assert add_to_gametypestable("\n".join(out) + "\n", [coast]).splitlines() == out


def test_strings_name_the_map():
    strings = globe_map("zombie_coast").strings()
    assert strings["ZMUI_ZOMBIE_COAST"] == "Call of the Dead"
    assert strings["ZMUI_ZOMBIE_COAST_STARTLOC_CAPS"] == "CALL OF THE DEAD"
