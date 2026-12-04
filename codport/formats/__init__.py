"""
Low-level file format readers.

These are deliberately thin and dependency-light: they read headers and
metadata, not pixels or vertices. The pipeline makes almost all of its
decisions from header data, and refusing to load payloads is what lets a
3-million-triangle map be analysed in seconds instead of minutes.
"""

from codport.formats.dds import DdsInfo, ensure_block_compressed, read_dds_header
from codport.formats.glb import GlbStats, read_glb_stats, rewrite_glb_material
from codport.formats.iwi import IWI_FORMATS, IwiInfo, read_iwi_header

__all__ = [
    "DdsInfo",
    "GlbStats",
    "IWI_FORMATS",
    "IwiInfo",
    "ensure_block_compressed",
    "read_dds_header",
    "read_glb_stats",
    "read_iwi_header",
    "rewrite_glb_material",
]
