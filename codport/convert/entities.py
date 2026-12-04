"""
Entity conversion.

    SOURCE_ENTITY -> NORMALISE -> IDENTIFY BEHAVIOUR -> FIND BO2 EQUIVALENT
                  -> TRANSLATE PROPERTIES -> GENERATE BO2 ENTITY

Entities are the highest-fidelity part of a Call of Duty map port, because the
mapents format is genuinely identical from IW3 through T6: the same Radiant
key/value blocks, the same origin and angle conventions, the same units. What
differs is *vocabulary* -- which classnames the destination engine recognises.

So the translation is: classname -> role -> a Black Ops II classname that
fulfils that role. The candidate classnames are checked against the set learned
from the user's own Black Ops II maps, which means the tool can say "Black Ops
II does not use this class" as a fact rather than an opinion.

An entity with no equivalent is **kept**, marked, and reported. Deleting it
would silently change the map; keeping it means a script looking it up still
finds something.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codport.codir.entity import CodirEntity, CodirEntityList, EntityRole
from codport.core.errors import Category, FindingLog, Severity
from codport.core.interfaces import ConversionContext, IEntityConverter, Result

#: Black Ops II classnames that fulfil each role, best first. The converter
#: picks the first candidate the BO2 database confirms; if the database has no
#: entity data, it takes the first and says the choice is unverified.
ROLE_CANDIDATES: dict[EntityRole, tuple[str, ...]] = {
    EntityRole.WORLDSPAWN: ("worldspawn",),
    EntityRole.PLAYER_SPAWN: (
        "info_player_start", "mp_global_intermission", "info_player_deathmatch",
    ),
    EntityRole.TEAM_SPAWN: ("mp_tdm_spawn", "mp_dm_spawn", "info_player_start"),
    EntityRole.INTERMISSION: ("mp_global_intermission", "info_intermission"),
    EntityRole.STATIC_MODEL: ("script_model", "misc_model"),
    EntityRole.BRUSH_MODEL: ("script_brushmodel",),
    EntityRole.SCRIPT_ANCHOR: ("script_struct", "script_origin", "info_null"),
    EntityRole.TRIGGER_USE: ("trigger_use", "trigger_use_touch"),
    EntityRole.TRIGGER_TOUCH: ("trigger_multiple", "trigger_once"),
    EntityRole.TRIGGER_RADIUS: ("trigger_radius", "trigger_multiple"),
    EntityRole.TRIGGER_DAMAGE: ("trigger_damage", "trigger_multiple"),
    EntityRole.TRIGGER_HURT: ("trigger_hurt", "trigger_damage"),
    EntityRole.TRIGGER_LOOK: ("trigger_lookat", "trigger_multiple"),
    EntityRole.LIGHT: ("light",),
    EntityRole.CORONA: ("info_corona_null", "script_struct"),
    EntityRole.REFLECTION_PROBE: ("reflection_probe", "script_struct"),
    EntityRole.PATH_NODE: ("node_pathnode",),
    EntityRole.NAV_HINT: ("node_pathnode", "script_struct"),
    EntityRole.INFO_VOLUME: ("info_volume", "trigger_multiple"),
    EntityRole.DOOR: ("script_brushmodel", "func_door"),
    EntityRole.WINDOW: ("script_brushmodel",),
    EntityRole.ELEVATOR: ("script_brushmodel",),
    EntityRole.TELEPORTER: ("trigger_use", "script_struct"),
    EntityRole.SWITCH: ("trigger_use",),
    EntityRole.INTERACTABLE: ("trigger_use",),
    EntityRole.PICKUP: ("script_model", "trigger_radius"),
    EntityRole.WEAPON_SPAWN: ("script_model", "trigger_use"),
    EntityRole.OBJECTIVE: ("script_struct",),
    EntityRole.FX_EMITTER: ("script_struct",),
    EntityRole.SOUND_EMITTER: ("script_origin", "script_struct"),
    EntityRole.CLIP: ("script_brushmodel",),
    EntityRole.ROPE: ("rope", "script_struct"),
    EntityRole.TURRET: ("misc_turret", "script_model"),
    EntityRole.DESTRUCTIBLE: ("script_brushmodel",),
    EntityRole.VEHICLE: ("script_vehicle", "script_model"),
    EntityRole.AI_ACTOR: ("script_struct",),
    EntityRole.ENEMY_SPAWNER: ("script_struct",),
}

#: Keys that are meaningless outside their source engine and are dropped.
#: Everything else is preserved, because an unrecognised key is inert in BO2
#: whereas a dropped one may be exactly what a script reads.
#:
#: `def` used to be in here. It is not meaningless: on a `light` entity it
#: names the `gfxlightdef` the engine builds the light from, and Black Ops II's
#: own light entities carry it. Discarding it left a light the engine could not
#: construct, which is not a dimmer map -- it is an access violation during
#: level init. Dropping a key is never inert; see `_light_is_supportable`.
DISCARD_KEYS: frozenset[str] = frozenset({"pl#", "lightpriority"})

#: Light entities Black Ops' scripts flicker on top of the baked lighting (`maps\_lights`: fire_flicker
#: sets 0.25-6x intensity every 0.1 s) that are *not* carried. Empty again since v92: v78 dropped
#: Coast's 14 as harsh white patches, from before the reflection and light-grid fixes; they are what
#: lights the boat's lamps in Black Ops, so they are carried again. Name them here to drop them.
SCRIPTED_FLICKER_LIGHTS: frozenset[str] = frozenset()

#: Roles whose Black Ops II implementation is a script, not an entity class.
#: These get a behaviour adapter: the entity survives as a named anchor and the
#: script layer is told to wire it up.
NEEDS_ADAPTER: frozenset[EntityRole] = frozenset(
    {EntityRole.ENEMY_SPAWNER, EntityRole.AI_ACTOR, EntityRole.TELEPORTER,
     EntityRole.ELEVATOR, EntityRole.OBJECTIVE}
)


@dataclass
class EntityAdapter:
    """An entity whose behaviour must be reimplemented in script."""

    targetname: str
    role: EntityRole
    source_classname: str
    origin: str
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "targetname": self.targetname,
            "role": str(self.role),
            "source_classname": self.source_classname,
            "origin": self.origin,
            "note": self.note,
        }


@dataclass
class ConvertedEntities:
    entities: list[CodirEntity] = field(default_factory=list)
    adapters: list[EntityAdapter] = field(default_factory=list)
    renamed: dict[str, str] = field(default_factory=dict)
    unmapped: dict[str, int] = field(default_factory=dict)
    dropped_keys: int = 0
    dropped_lights: int = 0
    """Lights Black Ops II could not have built. See `_light_is_supportable`."""
    dropped_models: dict[str, int] = field(default_factory=dict)
    """Model name -> entities made invisible because nothing provides it."""
    dropped_destructibles: dict[str, int] = field(default_factory=dict)
    """Definition name -> props left intact because it cannot be built."""
    confidence: float = 0.0

    def render(self) -> str:
        return "\n".join(e.render() for e in self.entities) + "\n"

    def to_dict(self) -> dict[str, Any]:
        return {
            "count": len(self.entities),
            "renamed": self.renamed,
            "unmapped": self.unmapped,
            "adapters": [a.to_dict() for a in self.adapters],
            "dropped_keys": self.dropped_keys,
            "dropped_lights": self.dropped_lights,
            "dropped_models": self.dropped_models,
            "dropped_destructibles": self.dropped_destructibles,
            "confidence": round(self.confidence, 4),
        }


class EntityConverter(IEntityConverter):
    """Translates the whole entity list in one pass."""

    def __init__(self, classname_map: dict[str, str] | None = None) -> None:
        self.classname_map = {k.lower(): v for k, v in (classname_map or {}).items()}
        #: Every xmodel the finished map can resolve. Built once per run.
        self._model_names: set[str] | None = None

    def convert(
        self, asset: CodirEntityList, context: ConversionContext
    ) -> Result[ConvertedEntities]:
        findings = FindingLog()
        out = ConvertedEntities()
        db = context.bo2db
        known = db.entity_classnames if db else set()

        for entity in asset:
            translated = self._translate(entity, known, out, findings, context)
            if translated is not None:
                out.entities.append(translated)

        self._report(asset, out, findings, bool(known))
        out.confidence = self._confidence(asset, out, bool(known))
        return Result(value=out, findings=findings, confidence=out.confidence)

    # ---- one entity ------------------------------------------------------

    def _translate(
        self,
        entity: CodirEntity,
        known: set[str],
        out: ConvertedEntities,
        findings: FindingLog,
        context: ConversionContext,
    ) -> CodirEntity | None:
        if context.is_ignored(entity.targetname or entity.classname):
            return None

        if entity.classname == "light" and not self._light_is_supportable(
            entity, out, findings, context
        ):
            return None

        self._strip_dangling_model(entity, out, findings, context)
        self._strip_unbuildable_destructible(entity, out, findings, context)

        target = self._choose_classname(entity, known, out)

        keys = {k: v for k, v in entity.keys.items() if k.lower() not in DISCARD_KEYS}
        out.dropped_keys += len(entity.keys) - len(keys)
        keys["classname"] = target

        if target != entity.classname:
            out.renamed[entity.classname] = target
            # Keep the original so a script or a human can still tell what this
            # was. An entity that changed class silently is unfixable later.
            keys["codport_source_classname"] = entity.classname

        if entity.role in NEEDS_ADAPTER:
            name = entity.targetname or f"codport_{entity.role}_{entity.index}"
            keys.setdefault("targetname", name)
            out.adapters.append(
                EntityAdapter(
                    targetname=name,
                    role=entity.role,
                    source_classname=entity.classname,
                    origin=entity.transform.origin.to_str(),
                    note=(
                        "Black Ops II has no drop-in entity class for this "
                        "behaviour; it survives as a named anchor for script to "
                        "wire up."
                    ),
                )
            )

        return CodirEntity(
            index=entity.index,
            classname=target,
            role=entity.role,
            transform=entity.transform,
            keys=keys,
        )

    def _resolvable_models(self, context: ConversionContext) -> set[str] | None:
        """
        Every xmodel name the finished map can actually resolve.

        The union of what this port converted and what Black Ops II supplies
        from a loaded zone. Returns None when neither is known, so the caller
        can leave models alone rather than strip every one of them.
        """
        if self._model_names is not None:
            return self._model_names or None

        names: set[str] = set()
        converter = (getattr(context, "scratch", None) or {}).get("model_converter")
        names.update(getattr(converter, "converted", {}) or {})
        database = getattr(context, "bo2db", None)
        names.update(getattr(database, "linkable_models", set()) or set())

        self._model_names = names
        return names or None

    def _strip_dangling_model(
        self,
        entity: CodirEntity,
        out: ConvertedEntities,
        findings: FindingLog,
        context: ConversionContext,
    ) -> None:
        """
        Remove a `model` key naming an xmodel nothing will load.

        Black Ops II resolves a model name to an `XModel*` when the entity
        spawns and does not check the result. A name that resolves nowhere
        leaves a null there, and the renderer dereferences it the moment the
        entity enters the cull pass:

            fld dword ptr [eax + 0xA8]      ; XModel::radius, eax = 0

        which is an access violation the first time the player turns to face
        it -- long after the map has loaded, so it reads as a random crash
        rather than a missing prop. On mp_area51 three Black Ops models that
        never converted accounted for fifteen entities.

        The entity is kept and only its model dropped. It stays where it was,
        keeps its targetname, and so still anchors whatever script looks it up;
        it is merely invisible, which is what a prop with no model should be.
        """
        model = (entity.keys.get("model") or "").strip()
        # `*N` is a brush model index into the map's own geometry, not a name.
        if not model or model.startswith("*"):
            return

        resolvable = self._resolvable_models(context)
        if resolvable is None or model in resolvable:
            return

        entity.keys.pop("model", None)
        out.dropped_models[model] = out.dropped_models.get(model, 0) + 1
        findings.emit(
            "ENT_MODEL_UNRESOLVABLE",
            Category.ENTITY,
            Severity.WARNING,
            f"{entity.classname} at {entity.keys.get('origin', '?')} names model "
            f"{model!r}, which neither this port nor Black Ops II provides; the "
            "entity is kept but made invisible",
            source_asset=model,
            likely_cause=(
                "The source model did not convert, and Black Ops II has no "
                "model of that name in a zone it loads."
            ),
            suggested_fix=(
                "Leaving the name in place is not a missing prop but a crash: "
                "the engine stores a null XModel and the renderer reads its "
                "radius during culling."
            ),
            auto_repairable=False,
            detail={"model": model, "classname": entity.classname},
        )

    def _strip_unbuildable_destructible(
        self,
        entity: CodirEntity,
        out: ConvertedEntities,
        findings: FindingLog,
        context: ConversionContext,
    ) -> None:
        """
        Remove a `destructibledef` key nothing will resolve.

        Black Ops II reads the definition's model without checking that the
        definition itself exists::

            mov eax, [eax + 4]      ; DestructibleDef::model, eax = 0

        so an unresolved name is an access violation the moment the player
        comes near the prop -- which is why it presents as "it crashed when I
        walked into the area with all the parts" rather than as a prop that
        will not break.

        Nothing can resolve one today. Black Ops II keeps every
        `destructibledef` **inside an individual map's fastfile** -- nine in
        mp_nuketown_2020, none at all in common_mp, common_zm, common or
        code_post_gfx_mp -- and OpenAssetTools has zone code for the asset but
        no T6 loader, so the port cannot build its own either. The set is still
        consulted rather than assumed empty, so this stops stripping by itself
        the day the definitions can be built.

        The prop keeps its model and stays where it is; it simply no longer
        breaks apart.
        """
        name = (entity.keys.get("destructibledef") or "").strip()
        if not name:
            return

        available = set((getattr(context, "scratch", None) or {}).get(
            "destructibledefs", ()) or ())
        database = getattr(context, "bo2db", None)
        available |= set(getattr(database, "linkable_destructibles", set()) or set())
        if name in available:
            return

        entity.keys.pop("destructibledef", None)
        out.dropped_destructibles[name] = out.dropped_destructibles.get(name, 0) + 1
        findings.emit(
            "ENT_DESTRUCTIBLE_UNBUILDABLE",
            Category.ENTITY,
            Severity.WARNING,
            f"{entity.classname} at {entity.keys.get('origin', '?')} names "
            f"destructible definition {name!r}, which cannot be provided; the "
            "prop is kept but no longer breaks apart",
            source_asset=name,
            likely_cause=(
                "Black Ops II ships destructibledefs only inside individual map "
                "fastfiles, and OpenAssetTools has no T6 loader to build one."
            ),
            suggested_fix=(
                "Leaving the name in place is a crash, not a static prop: the "
                "engine reads DestructibleDef::model off a null definition."
            ),
            auto_repairable=False,
            detail={"destructibledef": name, "classname": entity.classname},
        )

    @staticmethod
    def _carried_lightdefs(context: ConversionContext) -> set[str]:
        """
        The source's own light definitions the native world links into the zone: its primary lights
        carry theirs (codport.bo2.primary_lights, the same call the world build makes), and a script
        `light` entity is one of those lights. zombie_coast v75 dropped 15 lights naming white_light,
        which its built zone lists (`gfxlightdef,white_light`). Worked out once per conversion.
        """
        scratch = getattr(context, "scratch", None)
        if isinstance(scratch, dict) and "carried_lightdefs" in scratch:
            return scratch["carried_lightdefs"]
        carried: set[str] = set()
        try:
            if context.workspace.config.build.native_world:
                source = getattr(getattr(context.package, "world", None), "source_world", None)
                if source is not None and source.usable:
                    from codport.bo2.primary_lights import collect_primary_lights
                    from codport.formats.worldpkg import WorldPackage

                    lights = collect_primary_lights(WorldPackage.load(Path(source.package)),
                                                    Path(context.workspace.extracted))
                    carried = {d.name for d in lights.defs} if lights is not None else set()
        except Exception:  # noqa: BLE001 -- no world to read: nothing is carried, lights stay gated
            carried = set()
        if isinstance(scratch, dict):
            scratch["carried_lightdefs"] = carried
        return carried

    def _light_is_supportable(
        self,
        entity: CodirEntity,
        out: ConvertedEntities,
        findings: FindingLog,
        context: ConversionContext,
    ) -> bool:
        """
        Can Black Ops II actually build this `light` entity?

        Only if the `gfxlightdef` its `def` key names will be loaded. Black Ops
        II keeps nearly every light definition inside an individual map's
        fastfile -- `white_light` lives in `mp_dockside.ff` -- and the only one
        in an always-loaded zone is `light_dynamic`. OpenAssetTools has zone
        code for `GfxLightDef` but no T6 loader or dumper, so the definition
        cannot be carried across either.

        A light the engine cannot construct is not a dim map. `makelight` never
        turns the entity into a light, and the script that follows up with
        `MakeMixerLight` takes an access violation during level init:

            MakeMixerLight can only be called on ents that have been turned
            into lights using the 'makelight' command.

        So an unsupportable light is dropped and reported. The map's own baked
        lightmap and light grid already carry its lighting; what is lost is a
        script-animated light, which is worth strictly more than the level.
        """
        database = context.bo2db
        available = set(getattr(database, "linkable_lightdefs", set()) if database else set())
        lightdef = (entity.keys.get("def") or "").strip()
        # A light whose definition only the world's primary lights carry is buildable, but a scripted
        # one is not worth it: zombie_coast v77 kept its 14 `fire_flicker` lights (white_light), whose
        # script sets them 0.25-6x every tenth of a second on top of lighting the lightmaps already
        # hold, and in game (v78) the boat was "way too messed up looking" -- harsh white patches.
        # They are dropped again, as through v76; the baked lighting stays.
        carried = self._carried_lightdefs(context)
        if lightdef in carried and entity.targetname not in SCRIPTED_FLICKER_LIGHTS:
            available |= carried

        if lightdef and available and lightdef in available:
            return True
        # With no database there is nothing to check against, and refusing every
        # light on a degraded database would be worse than the risk.
        if not available:
            return True

        # The engine names the position in its own error, and it is what gets
        # pasted into Radiant to find the thing, so prefer the source's own
        # spelling of it over the parsed transform.
        origin = entity.keys.get("origin") or entity.transform.origin.to_str()

        out.dropped_lights += 1
        findings.emit(
            "ENT_LIGHT_NO_LIGHTDEF",
            Category.ENTITY,
            Severity.WARNING,
            f"light at {origin} names light definition "
            f"{lightdef or '(none)'}, which Black Ops II will not have loaded; "
            "the light is dropped",
            source_asset=entity.targetname or "light",
            likely_cause=(
                "Black Ops II ships gfxlightdefs inside individual map "
                "fastfiles, so only " + (", ".join(sorted(available)) or "none")
                + " can be relied on."
            ),
            suggested_fix=(
                "Keeping it would abort the level: the engine cannot run "
                "makelight on it, and MakeMixerLight then faults during init."
            ),
            auto_repairable=False,
            detail={"def": lightdef, "available": sorted(available)},
        )
        return False

    def _choose_classname(
        self, entity: CodirEntity, known: set[str], out: ConvertedEntities
    ) -> str:
        # 1. An explicit plugin rename.
        mapped = self.classname_map.get(entity.classname.lower())
        if mapped:
            return mapped

        # 2. The class exists in BO2 unchanged -- by far the common case.
        if known and entity.classname in known:
            return entity.classname

        # 3. Pick a candidate for the role that BO2 confirms.
        candidates = ROLE_CANDIDATES.get(entity.role, ())
        for candidate in candidates:
            if not known or candidate in known:
                return candidate

        # 4. Nothing confirmed. Keep the original and count it.
        out.unmapped[entity.classname] = out.unmapped.get(entity.classname, 0) + 1
        return candidates[0] if candidates else entity.classname

    # ---- reporting -------------------------------------------------------

    def _report(
        self,
        source: CodirEntityList,
        out: ConvertedEntities,
        findings: FindingLog,
        have_db: bool,
    ) -> None:
        if not have_db:
            findings.emit(
                "ENT_NO_BO2_CLASSNAMES",
                Category.ENTITY,
                Severity.WARNING,
                "no Black Ops II entity classnames were learned, so class "
                "translations could not be verified",
                likely_cause="The BO2 database was built without reading a map zone.",
                suggested_fix="Rebuild the database with a Black Ops II install "
                              "configured.",
                confidence=0.5,
            )

        for original, target in out.renamed.items():
            findings.emit(
                "ENT_CLASS_TRANSLATED",
                Category.ENTITY,
                Severity.INFO,
                f"entity class {original!r} translated to {target!r}",
                source_asset=original,
                dest_asset=target,
                detail={"count": len(source.by_classname(original))},
            )

        for classname, count in out.unmapped.items():
            findings.emit(
                "ENT_NO_EQUIVALENT",
                Category.ENTITY,
                Severity.WARNING,
                f"{count} x {classname!r} has no confirmed Black Ops II equivalent",
                source_asset=classname,
                likely_cause="The class does not appear in any Black Ops II map that "
                             "was read.",
                suggested_fix="The entity is kept so scripts can still find it. Add an "
                              "entity mapping override if you know the BO2 class.",
                auto_repairable=False,
                detail={"count": count},
            )

        if out.adapters:
            by_role: dict[str, int] = {}
            for adapter in out.adapters:
                by_role[str(adapter.role)] = by_role.get(str(adapter.role), 0) + 1
            findings.emit(
                "ENT_BEHAVIOUR_ADAPTER",
                Category.ENTITY,
                Severity.WARNING,
                f"{len(out.adapters)} entities need a script behaviour adapter",
                likely_cause="Black Ops II implements these behaviours in script "
                             "rather than as entity classes.",
                suggested_fix="Each is preserved as a named anchor. See the generated "
                              "adapter stub in bo2/scripts/.",
                detail={"by_role": by_role},
            )

        if not out.entities:
            findings.emit(
                "ENT_EMPTY",
                Category.ENTITY,
                Severity.FATAL,
                "the converted map has no entities",
                auto_repairable=False,
            )
        elif not any(
            e.role in (EntityRole.PLAYER_SPAWN, EntityRole.TEAM_SPAWN) for e in out.entities
        ):
            findings.emit(
                "ENT_NO_PLAYER_SPAWN",
                Category.ENTITY,
                Severity.ERROR,
                "the converted map has no player spawn; players cannot enter it",
                likely_cause="The source map used a spawn class that was not "
                             "recognised, or spawns are created by script.",
                suggested_fix="Add an info_player_start, or confirm the map's script "
                              "creates spawns at runtime.",
                auto_repairable=True,
            )

    def _confidence(
        self, source: CodirEntityList, out: ConvertedEntities, have_db: bool
    ) -> float:
        if not len(source):
            return 0.0
        unmapped = sum(out.unmapped.values())
        score = 1.0 - (unmapped / len(source))
        if out.adapters:
            score -= min(0.2, len(out.adapters) / len(source))
        if not have_db:
            # Unverified translations cannot be scored as though they were.
            score = min(score, 0.7)
        return max(0.0, min(score, 0.99))


def generate_adapter_stub(adapters: list[EntityAdapter], map_name: str) -> str:
    """
    Emit a GSC stub wiring up entities that need script behaviour.

    A stub rather than an implementation: codport knows *what* has to be
    reimplemented and where it is, but not how the original behaved in detail.
    Generating plausible-looking gameplay code would be guessing.
    """
    lines = [
        "// Behaviour adapters generated by codport.",
        f"// Map: {map_name}",
        "//",
        "// Each entity below had no drop-in Black Ops II entity class. It has been",
        "// preserved as a named anchor with its original position. Implement the",
        "// behaviour here; codport deliberately does not guess at gameplay logic.",
        "",
        "#include maps\\mp\\_utility;",
        "",
        "init()",
        "{",
    ]

    by_role: dict[EntityRole, list[EntityAdapter]] = {}
    for adapter in adapters:
        by_role.setdefault(adapter.role, []).append(adapter)

    for role, group in sorted(by_role.items(), key=lambda kv: str(kv[0])):
        lines.append(f"\t// ---- {role} ({len(group)}) ----")
        for adapter in group[:50]:
            lines.append(
                f'\t// was {adapter.source_classname} at {adapter.origin}'
            )
            lines.append(
                f'\t// ent = getEnt( "{adapter.targetname}", "targetname" );'
            )
        if len(group) > 50:
            lines.append(f"\t// ... and {len(group) - 50} more")
        lines.append("")

    lines += ["}", ""]
    return "\n".join(lines)
