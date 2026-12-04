"""
The bone -> hit location table a model needs for bullets to do anything.

OpenAssetTools builds `XModel::partClassification` from a `partclassification.csv` (bone,hitloc) on
the asset search path. Without one every bone is hitloc "none", and in Black Ops II a hit on "none"
is not damage: on zombie_coast (2026-09-18) guns hit zombies and did nothing while grenades killed
them. codport writes the table into every zone it builds models into: the bone classifications the
source models themselves carry (the OAT fork's Unlinker dumps `partClassification` per xmodel), over
a default taken from Black Ops' own human skeleton (159 bones, from zombie_coast and common_zombie).
"""

from __future__ import annotations

import collections
import json
from pathlib import Path
from typing import Iterable

HITLOCS = frozenset({
    "none", "helmet", "head", "neck", "torso_upper", "torso_lower", "right_arm_upper", "left_arm_upper",
    "right_arm_lower", "left_arm_lower", "right_hand", "left_hand", "right_leg_upper", "left_leg_upper",
    "right_leg_lower", "left_leg_lower", "right_foot", "left_foot", "gun",
})

DEFAULT: tuple[tuple[str, str], ...] = (
    ("back_low", "torso_lower"),
    ("back_mid", "torso_lower"),
    ("head", "head"),
    ("j_ankle_le", "left_foot"),
    ("j_ankle_ri", "right_foot"),
    ("j_ball_le", "left_foot"),
    ("j_ball_ri", "right_foot"),
    ("j_bridge", "head"),
    ("j_brow_in_le", "head"),
    ("j_brow_in_ri", "head"),
    ("j_brow_le", "head"),
    ("j_brow_out_le", "head"),
    ("j_brow_out_ri", "head"),
    ("j_brow_ri", "head"),
    ("j_cheek_le", "head"),
    ("j_cheek_ri", "head"),
    ("j_cheekpuff_le", "head"),
    ("j_cheekpuff_ri", "head"),
    ("j_chin_skinroll", "head"),
    ("j_clavicle_le", "torso_upper"),
    ("j_clavicle_ri", "torso_upper"),
    ("j_ear_l", "head"),
    ("j_ear_r", "head"),
    ("j_elbow_bulge_le", "left_arm_upper"),
    ("j_elbow_bulge_ri", "right_arm_upper"),
    ("j_elbow_le", "left_arm_lower"),
    ("j_elbow_ri", "right_arm_lower"),
    ("j_eye_l", "head"),
    ("j_eye_lid_bot_le", "head"),
    ("j_eye_lid_bot_ri", "head"),
    ("j_eye_lid_top_le", "head"),
    ("j_eye_lid_top_ri", "head"),
    ("j_eye_r", "head"),
    ("j_eyeball_le", "head"),
    ("j_eyeball_ri", "head"),
    ("j_flesh_le", "left_hand"),
    ("j_flesh_ri", "right_hand"),
    ("j_forehead_le", "head"),
    ("j_forehead_ri", "head"),
    ("j_hat", "head"),
    ("j_head", "head"),
    ("j_head_end", "head"),
    ("j_head_ponytail_1", "head"),
    ("j_head_ponytail_2", "head"),
    ("j_head_ponytail_3", "head"),
    ("j_head_ponytail_4", "head"),
    ("j_helmet", "helmet"),
    ("j_hip_le", "left_leg_upper"),
    ("j_hip_ri", "right_leg_upper"),
    ("j_hiptwist_le", "left_leg_upper"),
    ("j_hiptwist_ri", "right_leg_upper"),
    ("j_index_le_0", "left_hand"),
    ("j_index_le_1", "left_hand"),
    ("j_index_le_2", "left_hand"),
    ("j_index_le_3", "left_hand"),
    ("j_index_ri_0", "right_hand"),
    ("j_index_ri_1", "right_hand"),
    ("j_index_ri_2", "right_hand"),
    ("j_index_ri_3", "right_hand"),
    ("j_jaw", "head"),
    ("j_knee_bulge_le", "left_leg_lower"),
    ("j_knee_bulge_ri", "right_leg_lower"),
    ("j_knee_le", "left_leg_lower"),
    ("j_knee_ri", "right_leg_lower"),
    ("j_levator_le", "head"),
    ("j_levator_ri", "head"),
    ("j_lip_bot_le", "head"),
    ("j_lip_bot_out_le", "head"),
    ("j_lip_bot_out_ri", "head"),
    ("j_lip_bot_ri", "head"),
    ("j_lip_top_le", "head"),
    ("j_lip_top_out_le", "head"),
    ("j_lip_top_out_ri", "head"),
    ("j_lip_top_ri", "head"),
    ("j_lip_upper_le", "head"),
    ("j_lip_upper_out_le", "head"),
    ("j_lip_upper_out_ri", "head"),
    ("j_lip_upper_ri", "head"),
    ("j_mainroot", "torso_lower"),
    ("j_mid_le_0", "left_hand"),
    ("j_mid_le_1", "left_hand"),
    ("j_mid_le_2", "left_hand"),
    ("j_mid_le_3", "left_hand"),
    ("j_mid_ri_0", "right_hand"),
    ("j_mid_ri_1", "right_hand"),
    ("j_mid_ri_2", "right_hand"),
    ("j_mid_ri_3", "right_hand"),
    ("j_mouth_le", "head"),
    ("j_mouth_ri", "head"),
    ("j_neck", "neck"),
    ("j_nose_le", "head"),
    ("j_nose_ri", "head"),
    ("j_pinky_le_0", "left_hand"),
    ("j_pinky_le_1", "left_hand"),
    ("j_pinky_le_2", "left_hand"),
    ("j_pinky_le_3", "left_hand"),
    ("j_pinky_ri_0", "right_hand"),
    ("j_pinky_ri_1", "right_hand"),
    ("j_pinky_ri_2", "right_hand"),
    ("j_pinky_ri_3", "right_hand"),
    ("j_pinkypalm_le", "left_hand"),
    ("j_pinkypalm_ri", "right_hand"),
    ("j_ponytail_1", "head"),
    ("j_ponytail_2", "head"),
    ("j_ponytail_3", "head"),
    ("j_ponytail_4", "head"),
    ("j_ring_le_0", "left_hand"),
    ("j_ring_le_1", "left_hand"),
    ("j_ring_le_2", "left_hand"),
    ("j_ring_le_3", "left_hand"),
    ("j_ring_ri_0", "right_hand"),
    ("j_ring_ri_1", "right_hand"),
    ("j_ring_ri_2", "right_hand"),
    ("j_ring_ri_3", "right_hand"),
    ("j_ringpalm_le", "left_hand"),
    ("j_ringpalm_ri", "right_hand"),
    ("j_shoulder_le", "left_arm_upper"),
    ("j_shoulder_ri", "right_arm_upper"),
    ("j_shoulderraise_le", "torso_upper"),
    ("j_shoulderraise_ri", "torso_upper"),
    ("j_shouldertwist_le", "left_arm_upper"),
    ("j_shouldertwist_ri", "right_arm_upper"),
    ("j_sleave_reshape_bottom_le_1", "left_arm_lower"),
    ("j_sleave_reshape_bottom_le_2", "left_arm_lower"),
    ("j_sleave_reshape_top_le_1", "left_arm_lower"),
    ("j_sleave_reshape_top_le_2", "left_arm_lower"),
    ("j_sleave_reshape_top_le_3", "left_arm_lower"),
    ("j_sleave_reshape_top_ri_1", "right_arm_lower"),
    ("j_sleave_reshape_top_ri_2", "right_arm_lower"),
    ("j_sleave_reshape_top_ri_3", "right_arm_lower"),
    ("j_spine4", "torso_upper"),
    ("j_spinelower", "torso_lower"),
    ("j_spineupper", "torso_upper"),
    ("j_thumb_le_0", "left_hand"),
    ("j_thumb_le_1", "left_hand"),
    ("j_thumb_le_2", "left_hand"),
    ("j_thumb_le_3", "left_hand"),
    ("j_thumb_ri_0", "right_hand"),
    ("j_thumb_ri_1", "right_hand"),
    ("j_thumb_ri_2", "right_hand"),
    ("j_thumb_ri_3", "right_hand"),
    ("j_tongue", "head"),
    ("j_webbing_le", "left_hand"),
    ("j_webbing_ri", "right_hand"),
    ("j_wrist_le", "left_hand"),
    ("j_wrist_ri", "right_hand"),
    ("j_wristtwist_le", "left_arm_lower"),
    ("j_wristtwist_ri", "right_arm_lower"),
    ("neck", "neck"),
    ("pelvis", "torso_lower"),
    ("shoulder", "right_arm_upper"),
    ("tag_eye", "head"),
    ("tag_inhand", "torso_upper"),
    ("tag_knife_attach", "left_hand"),
    ("tag_stowed_back", "torso_upper"),
    ("tag_weapon_chest", "torso_upper"),
    ("tag_weapon_left", "gun"),
    ("tag_weapon_right", "gun"),
    ("torso_stabilizer", "torso_lower"),
)


def from_source_models(paths: Iterable[Path]) -> dict[str, str]:
    """bone -> hitloc, the most common non-"none" classification across the given xmodel JSONs."""
    votes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for path in paths:
        try:
            parts = json.loads(Path(path).read_text(encoding="utf-8")).get("partClassification") or {}
        except (OSError, ValueError):
            continue
        for bone, hitloc in parts.items():
            if isinstance(hitloc, str) and hitloc in HITLOCS and hitloc != "none":
                votes[bone.lower()][hitloc] += 1
    return {bone: counts.most_common(1)[0][0] for bone, counts in votes.items()}


def write_table(zone_raw: Path, source_models: Iterable[Path]) -> tuple[Path, int, int]:
    """Write zone_raw/partclassification.csv; returns (path, rows, rows from the source models)."""
    table = dict(DEFAULT)
    measured = from_source_models(source_models)
    table.update(measured)
    path = Path(zone_raw) / "partclassification.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{bone},{hitloc}" for bone, hitloc in sorted(table.items())]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path, len(table), len(measured)
