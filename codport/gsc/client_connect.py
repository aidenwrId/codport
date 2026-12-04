"""
Black Ops' client connect callbacks, called the way Black Ops called them.

Black Ops' `clientscripts\\_callbacks::Callback( event, clientNum )` ran every `OnPlayerConnect_Callback`
function as `player thread [[ func ]]( clientNum )`. Black Ops II keeps the registration's name
(`onplayerconnect_callback`) but its `callback( event )` threads each function with no argument at all, so a
Black Ops function got `undefined` for its local client number and died at its first use of it: on
zombie_coast `coast_player_connect` never lit the flares, burst the power-on effects or ran Deadshot's
client half (v164: "flare is not on fire").

So a client script's `OnPlayerConnect_Callback( f )` registers through `codport_onplayerconnect_callback`,
whose single Black Ops II callback hands each function the connecting player's local client number.
"""

from __future__ import annotations

import re

CALL = re.compile(r"(?<![\w\\:])OnPlayerConnect_Callback(\s*\()", re.IGNORECASE)
NAME = "codport_onplayerconnect_callback"

ADAPTER = r"""
// codport: Black Ops' OnPlayerConnect_Callback -- its functions take the local client number, which Black
// Ops II's on_player_connect callback does not pass (codport/gsc/client_connect.py).
codport_onplayerconnect_callback( func )
{
	if ( !isdefined( level.codport_connect_funcs ) )
	{
		level.codport_connect_funcs = [];
		clientscripts\mp\zombies\_callbacks::addcallback( "on_player_connect", ::codport_onplayerconnect_dispatch );
	}
	level.codport_connect_funcs[ level.codport_connect_funcs.size ] = func;
}

codport_onplayerconnect_dispatch()
{
	localclientnum = self getlocalclientnumber();
	for ( i = 0; i < level.codport_connect_funcs.size; i++ )
		self thread [[ level.codport_connect_funcs[i] ]]( localclientnum );
}
"""


def adapt_connect_callbacks(text: str) -> tuple[str, int]:
    """`text` with its connect registrations through the adapter (appended once); and how many."""
    if f"\n{NAME}(" in text:
        return text, 0
    out, count = CALL.subn(NAME + r"\1", text)
    if not count:
        return text, 0
    return out.rstrip("\n") + "\n" + ADAPTER, count
