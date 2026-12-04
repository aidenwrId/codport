"""
COD Universal Map Porting Tool.

A semantic compiler that ports Call of Duty maps from other engine generations
into Call of Duty: Black Ops II (T6).

The pipeline is deliberately NOT "decompile then recompile". Every source asset
is parsed into a neutral intermediate representation (CODIR), compared against
what BO2 can actually express, converted, repaired and validated before any BO2
asset is emitted. See docs/ARCHITECTURE.md.
"""

from codport.version import APP_NAME, APP_SHORT, __version__

__all__ = ["APP_NAME", "APP_SHORT", "__version__"]
