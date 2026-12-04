# v170 — morning notes

## New in v170
- **George's eyes**: the eye glow is re-applied when his rise finishes and after every model swap (it was attached while he was still hidden under the water, so it never showed).
- **George's defeat effects**: when he's beaten (or sent away by an upgraded V-R11 in the water), blue lightning plays on his neck and lower spine and his lamp switches to the defeat glow, until he sinks. BO1 did this; the port never did.
- **Lifeboat / crane hook diagnostic**: run `set codport_debug_props 1` before loading the map. A line prints for each boat and hook the server finds, with its animation length.
- Everything from v169: AI-only walls around props, full freeze, head hit printer (with "messages + log" on).

## Test list
1. **Props** (from v169): George and zombies stop at rocks, railings and banisters; zombies still reach everywhere; players aren't blocked.
2. **Head hitbox**: turn on "messages + log", shoot calm George in the head only, then angry George. Tell me what prints (`george hit <part> <damage> angry <0/1>`).
3. **Eyes**: does George have glowing eyes after he rises? After he's been angry and calmed down?
4. **Defeat**: beat him (George page → defeat). Blue lightning on his neck/spine and the lamp glow change until he sinks?
5. **Boats**: `set codport_debug_props 1`, load the map, tell me what prints (or that nothing prints) and whether the boats/hooks move.

## Still open — what I need from you
| Item | What I found | What I need |
|---|---|---|
| Lighthouse beam faint, box sky beam faint, George's water burst faint, V-R11 blue, PaP electric | The translated shaders match BO1's math exactly (BO1 has the same brightness weighting); the colour data is right. The difference is likely in BO1's glow/bloom post-processing, which isn't a shader. | A BO1 frame capture and a BO2 one of the same spot (lighthouse beam, V-R11 cloud). gfxcap via lan_capture.py, LAN only, removed after. |
| Deadshot no yellow light | BO1 lights Deadshot with the Double Tap light effect (`misc/fx_zombie_cola_dtap_on`), the same as the port, and it's in the map. | A screenshot of the machine powered on, BO1 vs port, so I can see whether the light is missing or just a different colour. |
| Perk lighting too bright (PhD) | The perk light effects' light data is byte-identical to BO2's own copies (Speed Cola, Double Tap/Deadshot, Mule Kick, Stamin-Up), so they're as bright as on a stock BO2 map. Only Quick Revive differs: BO2 dimmed its own to 64%; the port keeps BO1's 100%. So "too bright" is BO2's engine lighting the same light more strongly than BO1. | A BO1 vs port screenshot of one machine with power on, to set a scale. |
| Bloom (faint beams, box beam, water burst) | BO2 vision files have no bloom settings (all 41 stock ones checked); BO1's bloom counts 64x in its final curve and isn't carried. A map can't change BO2's bloom through its vision file. | The captures above, to tune a compensation against. |
| Revive symbol / QR lights in co-op | Can't reproduce solo. | A co-op session (or the test player) when you can. |
| Random crash 23:02 | The crash address isn't inside any loaded module; the last script error was in the stock health-regen script. | Tell me if it happens again and what you were doing. |
| George walks through / on top of zombies | BO1 never sets any push or block settings for him. | Was it like this before v168? |
