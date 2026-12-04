# Coast — test list (updated 2026-10-03 afternoon)

Confirmed fixed by you: hitboxes, headshots (100 points), door sounds, Mule Kick, power-up icons,
George's lamp lights.

## In v165 (building; installs when the game is closed)

1. **Footsteps on every surface** — Black Ops II plays walking steps from footstep tables
   (`default_1st_person` ...) that every stock map links; the port linked none, so only jumps/landings
   (script-played) made sound. Our OAT fork now dumps and links them; the audit blocks a build without them.
2. **Flares not on fire / power-on burst / Deadshot's client part** — Black Ops II calls player-connect
   callbacks without the local client number Black Ops passed; Coast's `coast_player_connect` died on its
   first line. An adapter now passes it (audit-gated).
3. **Lifeboats / crane hooks still** — Black Ops II only animates a client-side model once it exists
   (`waittill_dobj`); added before the animation starts.
4. **Announcer cut off** — the voice limit let your character's reply steal the announcer's line; Black
   Ops' announcer aliases are now outside it, like Black Ops II's own announcer.
5. **Crates by Mule Kick don't break** — they were there but kept the engine's 0 health; they now get a
   large engine health and count Black Ops' 100 themselves.
6. **George runs through you during the light slam** — he is now held where the slam starts.

5 and 6 are also in the installed hotpatch, so you can test them before v165.

## Still open — need more from you

- **V-R11 blue cloud** — the effect's colours in the build are Black Ops' yellow/orange, so the blue comes
  from how it draws. A LAN frame capture would show it: `python tools/gfxcap/lan_capture.py t6`, fire the
  V-R11, press F11.
- **Lighthouse beam / Mystery Box sky beam faint** — same: one capture looking at each.
- **PhD's light too bright** — it uses Black Ops' own perk light; a Black Ops screenshot of the same spot
  would tell me what "right" looks like.
- **Deadshot dark** — retest in v165 (its client half was in the broken connect callback).
- **Spectator crash** — did the bot actually go down and a round end with it spectating? If yes and no
  crash, it's gone.
- **QR lights in co-op, zipline gun** — need a second player.
- **George's textures** — a close screenshot of what looks wrong.

## Emblem

Re-run `python tools/emblem/make_bg_mod.py "your picture.png"` (the first version didn't ship the image).
