"""
Script conversion orchestration.

Wraps `codport.gsc` with the things only the whole package knows:

  * which scripts are siblings in this conversion, so an include pointing at
    another script being ported is not reported as missing from Black Ops II,
  * which assets actually survived, so a `precacheModel` for a model that did
    not make it is caught before the map is ever launched,
  * which scripts are worth translating at all.

That last one matters. A source map ships copies of its engine's shared
libraries -- `maps\\_zombiemode`, `maps\\_utility` and friends. Translating
those would embed a Black Ops-era gameplay library into a Black Ops II map and
override the game's own. They are deliberately **skipped and replaced by a
reference to BO2's equivalent**; only the map's own logic is translated.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codport.codir.script import CodirScript, ScriptDomain, ScriptKind
from codport.core.errors import Category, FindingLog, Severity
from codport.core.interfaces import ConversionContext, Result
from codport.gsc.script_paths import remap_path
from codport.gsc.translator import GscTranslator, TranslationResult, validate_with_gsc_tool

#: Script domains that are the map's own work and should be translated.
TRANSLATE_DOMAINS: frozenset[ScriptDomain] = frozenset(
    {
        ScriptDomain.MAP_LOGIC,
        ScriptDomain.MAP_FX,
        ScriptDomain.MAP_ART,
        ScriptDomain.CREATE_FX,
        ScriptDomain.WEAPON_LOGIC,
    }
)

#: Domains that are the source engine's libraries. Black Ops II has its own.
#:
#: Character scripts are not in here. A character is the map's own content -- `c_zom_soldier`
#: exists in zombie_coast.ff and nowhere else -- and skipping the domain left every aitype
#: calling `character\c_zom_soldier::main()` with nothing to call. The translator removed those
#: calls, so a Coast zombie could never have had its body, head or gib models. A character
#: script that would land on a path Black Ops II already ships is still refused, by
#: `_shadows_stock_script`, like any other script.
SKIP_DOMAINS: frozenset[ScriptDomain] = frozenset(
    {
        ScriptDomain.GAMEMODE_LIBRARY,
        ScriptDomain.ANIMSCRIPT,
        ScriptDomain.WEAPON,
    }
)


@dataclass
class ConvertedScript:
    name: str
    output_name: str
    source_path: str = ""
    translation: TranslationResult | None = None
    written_to: Path | None = None
    validated: bool = False
    validation_errors: list[str] = field(default_factory=list)
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "output_name": self.output_name,
            "written_to": str(self.written_to) if self.written_to else None,
            "validated": self.validated,
            "validation_errors": self.validation_errors,
            "confidence": round(self.confidence, 4),
            "translation": self.translation.to_dict() if self.translation else None,
        }


@dataclass
class ScriptConversionSummary:
    converted: dict[str, ConvertedScript] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)
    unsupported_calls: dict[str, int] = field(default_factory=dict)
    missing_assets: dict[str, list[str]] = field(default_factory=dict)
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "converted": {k: v.to_dict() for k, v in self.converted.items()},
            "skipped": self.skipped,
            "unsupported_calls": self.unsupported_calls,
            "missing_assets": self.missing_assets,
            "confidence": round(self.confidence, 4),
        }


class ScriptConverter:
    """Translates the map's own scripts into Black Ops II GSC."""

    def __init__(self, plugin: Any, translator: GscTranslator | None = None) -> None:
        self.plugin = plugin
        self.translator = translator

    def convert_all(self, context: ConversionContext) -> Result[ScriptConversionSummary]:
        findings = FindingLog()
        summary = ScriptConversionSummary()
        package = context.package

        translator = self.translator or self._build_translator(context, package)
        out_dir = context.workspace.zone_raw / "maps"
        out_dir.mkdir(parents=True, exist_ok=True)

        # Server scripts first: the zombies adapter derives the client's box list from the
        # server's weapon table (see `_adapt_zombies`).
        scripts = sorted(
            package.scripts.values(),
            key=lambda s: self._output_name(s, context).startswith("clientscripts/"),
        )
        from codport.gsc.clientflag_guard import plan_player_flags

        # Player client flags on bits Black Ops II's engine writes itself move to free numbers, on
        # server and client alike (codport.gsc.clientflag_guard).
        self._player_flag_plan = plan_player_flags([s.source or "" for s in scripts])
        if self._player_flag_plan:
            findings.emit(
                "SCR_PLAYER_FLAG_MOVED", Category.SCRIPT, Severity.INFO,
                "player client flags moved off bits Black Ops II's engine uses: "
                + ", ".join(f"{n} {o} -> {w}" for n, (o, w) in self._player_flag_plan.items()),
            )
        claimed: dict[str, str] = {}
        for index, script in enumerate(scripts):
            context.progress.progress(index, len(scripts), "scripts")

            reason = self._skip_reason(script) or self._mode_skip_reason(script, context)
            if reason:
                summary.skipped[script.name] = reason
                continue

            # Two scripts writing the same path means the second silently
            # destroys the first, and the loss only shows up in-game as an
            # unresolved function. Refuse rather than overwrite.
            out = self._output_name(script, context)
            if out in claimed:
                findings.emit(
                    "SCRIPT_OUTPUT_COLLISION",
                    Category.SCRIPT,
                    Severity.FATAL,
                    f"{script.name!r} and {claimed[out]!r} both map to {out!r}",
                    likely_cause=(
                        "Two source scripts share a leaf name in different "
                        "directories and the output path lost the directory."
                    ),
                    suggested_fix=(
                        "Script output paths must preserve the source tree. "
                        "Report this; it is a bug in codport, not in the map."
                    ),
                    detail={"output": out, "first": claimed[out], "second": script.name},
                )
                summary.skipped[script.name] = f"output path collides with {claimed[out]}"
                continue

            # Moving a script into BO2's tree can land it on a name BO2 already
            # uses. A script asset in a map fastfile does not sit beside the
            # stock one -- it replaces it for as long as the map is loaded, and
            # a Black Ops library translated into BO2's `_sticky_grenade` slot
            # would break the weapon for every script that calls it. BO2's own
            # copy is the better one; keep it.
            shadowed = self._shadows_stock_script(out, context)
            if shadowed:
                findings.emit(
                    "SCRIPT_SHADOWS_STOCK",
                    Category.SCRIPT,
                    Severity.WARNING,
                    f"{script.name!r} would be written over Black Ops II's own {out!r}",
                    source_asset=script.name,
                    dest_asset=out,
                    likely_cause=(
                        "The source engine keeps a library of the same name, and "
                        "moving it into Black Ops II's script tree collides with "
                        "the version the game ships."
                    ),
                    suggested_fix=(
                        "Black Ops II's version is used instead. Calls into it "
                        "resolve against the real game library."
                    ),
                    detail={"output": out},
                )
                summary.skipped[script.name] = f"Black Ops II ships its own {out}"
                continue

            claimed[out] = script.name

            converted = self._convert_one(script, translator, context, findings)
            if converted is not None:
                summary.converted[script.name] = converted

        self._init_source_flags(summary, context, findings)
        self._aggregate(summary, findings)
        self._check_asset_references(summary, context, findings)

        scores = [c.confidence for c in summary.converted.values()]
        summary.confidence = sum(scores) / len(scores) if scores else 0.0
        return Result(value=summary, findings=findings, confidence=summary.confidence)

    def _init_source_flags(
        self, summary: ScriptConversionSummary, context: ConversionContext, findings: FindingLog
    ) -> None:
        """Initialise, in the map's main(), flags the scripts set that only the source framework created."""
        from codport.bo2.stock_flags import add_flag_inits, uninitialised_set_flags

        # World at War only: Black Ops ports are left exactly as they were.
        if getattr(self.plugin, "engine", None) != "t4":
            return
        written = [c.written_to for c in summary.converted.values()
                   if c.written_to is not None and c.written_to.suffix == ".gsc" and c.written_to.is_file()]
        flags = uninitialised_set_flags(p.read_text(encoding="utf-8", errors="replace") for p in written)
        map_name = (context.config.source_map or "").lower()
        main = next((p for p in written if p.stem.lower() == map_name and "clientscripts" not in p.parts), None)
        if not flags or main is None:
            return
        text, count = add_flag_inits(main.read_text(encoding="utf-8"), flags)
        if count:
            main.write_text(text, encoding="utf-8")
            findings.emit(
                "SCR_SOURCE_FLAGS_INITIALISED", Category.SCRIPT, Severity.NOTE,
                f"{count} flags the source game's framework created are initialised in {main.name}: "
                + ", ".join(flags),
                likely_cause="Black Ops II's zombies framework does not create them.",
                suggested_fix="No action needed.",
                auto_repairable=False,
                detail={"flags": flags},
            )

    # ---- setup -----------------------------------------------------------

    def _builtin_names(self, context: ConversionContext) -> set[str]:
        """Black Ops II's builtin function names, from the game's own executable (empty when it is not found)."""
        from codport.bo2.exe_builtins import game_executable, read_builtin_tables

        toolchain = getattr(context, "toolchain", None)
        storage = getattr(toolchain, "plutonium_storage", None)
        exe = game_executable(storage, "zm" if context.config.gamemode() == "zm" else "mp")
        tables = read_builtin_tables(exe) if exe else None
        return {name for table in (tables or {}).values() for name in table}

    def _build_translator(self, context: ConversionContext, package: Any) -> GscTranslator:
        from codport.gsc.builtin_shadow import shadowing

        # Functions a script defines under a Black Ops II builtin's name (codport.gsc.builtin_shadow).
        self._shadowed = shadowing(
            ((s.name, s.source) for s in package.scripts.values() if not self._skip_reason(s)),
            self._builtin_names(context),
        )
        self._shadowed_all = {n for names in self._shadowed.values() for n in names}
        db = context.bo2db
        includes = set(db.script_includes) if db else set()

        # Sibling scripts in this conversion are legitimate include targets --
        # at the path they are *written to*, which is what an include rewritten
        # by the same rules will name.
        for script in package.scripts.values():
            out = self._output_name(script, context)
            includes.add(Path(out).with_suffix("").as_posix().replace("/", "\\").lower())

        # Scripts travelling with this port resolve at runtime because they
        # ship in the same fastfile, so they are exempt from the index check.
        siblings = {
            self._output_name(s, context).rsplit(".", 1)[0].lower()
            for s in package.scripts.values()
            if not self._skip_reason(s) and not self._mode_skip_reason(s, context)
        }

        from codport.gsc.builtin_shadow import defined_functions

        sibling_functions = {
            self._output_name(s, context).rsplit(".", 1)[0].lower(): defined_functions(s.source or "")
            for s in package.scripts.values()
            if not self._skip_reason(s) and not self._mode_skip_reason(s, context)
        }

        fx = context.scratch.get("fx")
        sound = context.scratch.get("sound")
        return GscTranslator(
            include_map=self.plugin.script_include_map(),
            function_map=context.config.script_mappings,
            known_bo2_symbols=set(db.script_symbols) if db else set(),
            known_bo2_includes=includes,
            fx_rewrites=dict(fx.rewrites) if fx is not None else {},
            # Effects with no Black Ops II equivalent. A script that still
            # names one loads nothing and then places nothing, which the
            # effect system reads as a null description.
            fx_unresolved={
                s.source
                for s in (fx.substitutions.values() if fx is not None else ())
                if not s.resolved
            },
            sound_rewrites=dict(sound.rewrites) if sound is not None else {},
            script_index=self._script_index(context),
            sibling_namespaces=siblings,
            sibling_functions=sibling_functions,
            path_rules=self.plugin.script_path_rules(),
            bootstraps=self.plugin.script_bootstraps(context.config.gamemode()),
            source_library=self._source_library(context),
            carried_animtrees={k: t.animations for k, t in self._carried_animtrees(context).items()},
            sun_reference=self._sun_reference(package),
            **self._ai_animations(context),
        )

    @staticmethod
    def _ai_animations(context: ConversionContext) -> dict:
        """
        The source's AI trees, and the animations the port can play as states on them
        (codport.bo2.ai_states): the source dump's own XAnims and the zombies donor's.
        """
        from codport.bo2.carried_animtrees import ai_trees

        extracted = getattr(context.workspace, "extracted", None)
        if not extracted or context.config.gamemode() != "zm":
            return {}
        root = Path(extracted)
        animations = {p.stem.lower() for p in (root / "xanim").glob("*.cpxa")}
        plan = context.scratch.get("zombie_types") or {}
        donor = Path(plan["donor"]) / "xanim" if plan.get("donor") else None
        if donor is not None and donor.is_dir():
            animations |= {p.stem.lower() for p in donor.glob("*.cpxa")}
        return {"ai_trees": {"generic_human", *ai_trees(root / "aitype")}, "ai_animations": animations}

    @staticmethod
    def _sun_reference(package: Any) -> float:
        """The source map's sun colour per channel (codport.gsc.client_sun)."""
        from codport.gsc.client_sun import sun_reference

        entities = getattr(package, "entities", None)
        world = entities.worldspawn() if entities is not None and hasattr(entities, "worldspawn") else None
        return sun_reference(dict(world.keys) if world is not None else None)

    def _carried_animtrees(self, context: ConversionContext) -> dict:
        """
        The source's own animtrees the port ships (codport.bo2.carried_animtrees), planned once.

        The pipeline writes them into the zone (`scratch["carried_animtrees"]`), but only those a
        translated script still declares.
        """
        from codport.bo2.carried_animtrees import ai_trees, plan_carried_trees

        cached = context.scratch.get("carried_animtrees")
        if cached is not None:
            return cached
        extracted = getattr(context.workspace, "extracted", None)
        index = self._script_index(context)
        plan: dict = {}
        if extracted and index is not None:
            root = Path(extracted)
            try:
                plan = plan_carried_trees(root / "animtrees", root / "xanim", index.has_animtree,
                                          exclude={"generic_human", *ai_trees(root / "aitype")})
            except OSError:
                plan = {}
        context.scratch["carried_animtrees"] = plan
        return plan

    def _source_library(self, context: ConversionContext):
        """The source game's helper scripts (codport.gsc.source_library), dumped once and cached."""
        from codport.bo2.db import default_cache_path
        from codport.gsc.source_library import LIBRARY_ZONES, ensure_source_library

        game = str(getattr(context.config, "source_game", "") or "").lower()
        toolchain = getattr(context, "toolchain", None)
        if game not in LIBRARY_ZONES or toolchain is None:
            return None
        install = toolchain.games.get(game) if hasattr(toolchain, "games") else None
        tool = toolchain.source_unlinker()
        try:
            return ensure_source_library(tool.path if tool.available else None, toolchain.runner,
                                         install.root if install else None, default_cache_path().parent, game)
        except (OSError, ValueError):
            return None

    def _script_index(self, context: ConversionContext):
        """
        Black Ops II's real script exports, built once and cached.

        Without this every namespaced call ships unchecked, and one that the
        engine cannot resolve aborts the map load entirely -- so the index is
        worth the one-off cost of unlinking and disassembling the game's own
        script libraries.
        """
        from codport.bo2.script_index import ScriptIndex, build_index, zones_for

        cached = context.scratch.get("script_index")
        if cached is not None:
            return cached

        toolchain = context.toolchain
        game = getattr(toolchain, "games", {}).get("t6")
        if game is None:
            return None

        mode = context.config.gamemode()
        cache = Path(context.workspace.root).parent / f"bo2_script_index_{mode}.json"
        index = ScriptIndex.load(cache)

        if index is None or not index:
            index = build_index(
                toolchain, zones_for(game.root, mode), progress=context.progress.progress
            )
            if index:
                index.save(cache)

        if index:
            index.exe_builtins = self._exe_builtins(toolchain, mode)
        context.scratch["script_index"] = index
        return index or None

    @staticmethod
    def _exe_builtins(toolchain, mode: str) -> dict[str, set[str]]:
        """Every builtin the game's executable resolves, by instance; developer-only and removed ones left out."""
        from codport.bo2.db import default_cache_path
        from codport.bo2.exe_builtins import game_executable, read_builtin_tables

        exe = game_executable(getattr(toolchain, "plutonium_storage", None), mode)
        tables = read_builtin_tables(exe, cache_dir=default_cache_path().parent) if exe else None
        out: dict[str, set[str]] = {}
        for key, table in (tables or {}).items():
            instance = key.split("|", 1)[0]
            out.setdefault(instance, set()).update(
                name for name, b in table.items() if not b.developer and b.max_args >= 0)
        return out

    def _shadows_stock_script(self, output_name: str, context: ConversionContext) -> bool:
        """
        True if Black Ops II already exports a script at this path.

        Answered from the index built out of the user's own install rather than
        a list, so it stays true for whichever fastfiles that install has.
        """
        index = self._script_index(context)
        if not index:
            return False
        return index.has_namespace(output_name.rsplit(".", 1)[0].lower())

    def _mode_skip_reason(self, script: CodirScript, context: ConversionContext) -> str:
        """A zombies map's game logic, left out of a multiplayer port (codport.gsc.mode_scripts)."""
        from codport.gsc.mode_scripts import multiplayer_skip_reason

        config = context.config
        return multiplayer_skip_reason(
            self._output_name(script, context), config.source_map or "", config.source_map_type, config.gamemode()
        )

    def _skip_reason(self, script: CodirScript) -> str:
        if script.script_kind is ScriptKind.RAWFILE:
            return "not a script"
        if script.domain in SKIP_DOMAINS:
            return (
                f"{script.domain} is a source-engine library; Black Ops II ships its "
                "own, and embedding this copy would override it"
            )
        if not script.source.strip():
            return "empty file"
        # Black Ops II ships its scripts compiled; there is no source to translate. A campaign level's are
        # campaign logic besides, and it gets the standard multiplayer scripts instead (native_world). Read as
        # text they failed at the first byte, 64 "blocking" parse errors on la_2.
        head = script.source.lstrip("﻿")[:4]
        if head[1:4] == "GSC" and head[:1] in ("\x80", "�", "€"):
            return "compiled bytecode (Black Ops II ships its scripts compiled); not translatable"
        return ""

    # ---- one script ------------------------------------------------------

    def _convert_one(
        self,
        script: CodirScript,
        translator: GscTranslator,
        context: ConversionContext,
        findings: FindingLog,
    ) -> ConvertedScript | None:
        from codport.convert.t5_weapons import with_zombiemode_setup

        result = translator.translate(with_zombiemode_setup(script.name, script.source), script.name)
        findings.extend(result.findings)
        if getattr(self, "_shadowed_all", None):
            from codport.gsc.builtin_shadow import rename

            result.output, renamed = rename(result.output, self._shadowed.get(script.name, set()), self._shadowed_all)
            if renamed:
                findings.emit(
                    "SCR_BUILTIN_NAME_RENAMED", Category.SCRIPT, Severity.INFO,
                    f"{script.name}: {renamed} use(s) of functions named like a Black Ops II builtin renamed codport_*",
                    detail={"names": sorted(self._shadowed.get(script.name, set()))},
                )

        # Write under the BO2 script tree so includes resolve the way the
        # rewritten paths expect.
        output_name = self._output_name(script, context)
        self._adapt_zombies(output_name, result, context, findings)
        self._apply_map_patches(output_name, result, context, findings)
        plan = getattr(self, "_player_flag_plan", None)
        if plan:
            from codport.gsc.clientflag_guard import apply_player_flag_plan

            result.output, _moved = apply_player_flag_plan(result.output, plan)
        if output_name.lower().endswith(".csc"):
            from codport.gsc.clientflag_guard import guard_clientflag_callbacks

            guarded = guard_clientflag_callbacks(result.output)
            result.output = guarded.text
            from codport.gsc.client_connect import adapt_connect_callbacks

            result.output, connects = adapt_connect_callbacks(result.output)
            if connects:
                findings.emit(
                    "SCR_CONNECT_CALLBACKS_ADAPTED", Category.SCRIPT, Severity.INFO,
                    f"{output_name}: {connects} player-connect callback(s) get their local client number, "
                    "as Black Ops passed it",
                    source_asset=output_name,
                )
            if guarded.guarded:
                findings.emit(
                    "SCR_CLIENTFLAG_GUARDED", Category.SCRIPT, Severity.INFO,
                    f"{output_name}: {len(guarded.guarded)} client-flag callbacks run only on a change of "
                    "their flag, as in Black Ops: " + ", ".join(guarded.guarded),
                    source_asset=output_name,
                )
        path = context.workspace.zone_raw / output_name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(result.output, encoding="utf-8")

        converted = ConvertedScript(
            name=script.name,
            output_name=output_name,
            source_path=script.source_path,
            translation=result,
            written_to=path,
            confidence=result.confidence,
        )

        # Mirror the analysis back onto CODIR so the graph and reports see it.
        script.translated = result.output
        script.parse_ok = result.parse_ok
        script.unsupported_calls = sorted(set(result.calls_unsupported))
        script.referenced_fx = result.referenced_fx
        script.referenced_sounds = result.referenced_sounds
        # Keep what ingest found (attach, xmodelalias lists) as well as what translation saw.
        script.precached_models = list(dict.fromkeys([*script.precached_models, *result.referenced_models]))
        script.referenced_targetnames = result.referenced_targetnames

        self._validate(converted, context, findings)
        return converted

    @staticmethod
    def _check_clientfield_gates(
        output_name: str, client_text: str, context: ConversionContext, findings: FindingLog
    ) -> None:
        """
        Server and client must register the same client fields or the client is dropped on connect
        (EXE_CLIENT_FIELD_MISMATCH); compare what decides them in the two finished scripts.
        """
        from codport.gsc.zombies_adapter import clientfield_gate_mismatches

        server_text = context.scratch.get("zombies_server_script")
        if server_text is None:
            return
        # Powerups the server includes from its other scripts (World at War's dlc3_code) count too.
        from codport.gsc.zombies_adapter import _included

        own = set(_included(server_text, "include_powerup"))
        server_text += "".join(
            f'\ninclude_powerup( "{name}" );' for name in context.scratch.get("zombies_powerups") or ()
            if name not in own
        )
        for mismatch in clientfield_gate_mismatches(server_text, client_text):
            findings.emit(
                "ZM_CLIENTFIELD_GATE_MISMATCH", Category.SCRIPT, Severity.FATAL,
                f"{output_name}: server and client scripts set {mismatch}; they would register "
                "different client fields and the client is dropped on connect (EXE_CLIENT_FIELD_MISMATCH)",
                source_asset=output_name,
                auto_repairable=False,
                detail={"mismatch": mismatch},
            )

    @staticmethod
    def _player_vox(context: ConversionContext) -> tuple:
        """The map's own player lines, from its source scripts and its alias tables (cached)."""
        cached = context.scratch.get("player_vox")
        if cached is not None:
            return cached
        from codport.gsc.player_vox import player_vox_table

        workspace = context.workspace
        texts = []
        for root in (workspace.extracted,):
            for path in list(Path(root).rglob("*.gsc")):
                try:
                    texts.append(path.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    pass
        tables = [*Path(workspace.zone_raw).glob("soundbank/*.aliases.csv"),
                  *Path(workspace.extracted).glob("soundbank/*.aliases.csv")]
        rows = tuple(player_vox_table(texts, tables))
        context.scratch["player_vox"] = rows
        return rows

    def _adapt_zombies(
        self,
        output_name: str,
        result: TranslationResult,
        context: ConversionContext,
        findings: FindingLog,
    ) -> None:
        """
        Add what Black Ops II's zombie mode needs to a Black Ops zombies map's main scripts.

        Only the map's own server and client main scripts, only for a Black Ops source, and only
        once the weapon donor has been built -- the weapon table and the player character come
        from it. See `codport.gsc.zombies_adapter`.
        """
        config = context.config
        facts_data = context.scratch.get("zombies")
        if config.gamemode() != "zm" or str(config.source_game or "").lower() not in ("t4", "t5") or not facts_data:
            return
        server = f"maps/mp/{config.source_map}.gsc"
        client = f"clientscripts/mp/{config.source_map}.csc"
        if output_name not in (server, client):
            return

        from codport.gsc.zombies_adapter import ZombiesFacts, adapt_client, adapt_server

        facts = ZombiesFacts(
            map_name=config.source_map,
            zone_weapons=frozenset(facts_data.get("weapons") or ()),
            character=facts_data.get("character"),
            perks=facts_data.get("perks"),
            perk_collision_model=facts_data.get("perk_collision_model"),
            perk_own_collision=tuple(facts_data.get("perk_own_collision") or ()),
            source_registrations=context.scratch.get("t5_weapon_registrations"),
            weapon_init_scripts=tuple(context.scratch.get("t5_weapon_init_scripts") or ()),
            alt_arsenal=facts_data.get("alt_arsenal"),
            player_vox=self._player_vox(context),
        )
        if output_name == server:
            adapted = adapt_server(result.output, facts)
            if adapted.table is not None:
                context.scratch["zombies_weapon_table"] = adapted.table
            # Every powerup the server includes registers a client field, wherever the include is:
            # World at War maps include theirs in Der Riese's dlc3_code::include_powerups() (Five Nights,
            # 2026-10-04: five on the server, none on the client, EXE_CLIENT_FIELD_MISMATCH).
            from codport.gsc.zombies_adapter import _included

            powerups = list(adapted.powerups)
            waw = str(config.source_game or "").lower() == "t4"
            for script in getattr(context.package, "scripts", {}).values() if waw else ():
                if str(getattr(script, "name", "")).endswith(".gsc"):
                    for name in _included(script.source or "", "include_powerup"):
                        if name not in powerups:
                            powerups.append(name)
            context.scratch["zombies_powerups"] = powerups
            context.scratch["zombies_server_script"] = adapted.text
        else:
            table = context.scratch.get("zombies_weapon_table")
            if table is None:
                findings.emit(
                    "ZM_ADAPTER_NO_TABLE", Category.SCRIPT, Severity.WARNING,
                    f"{output_name}: the server's weapon table was not built, so the box spin "
                    "list and the water riser flag were not added to the client",
                    source_asset=output_name,
                )
                return
            adapted = adapt_client(result.output, facts, table, context.scratch.get("zombies_powerups") or ())
            self._check_clientfield_gates(output_name, adapted.text, context, findings)
        result.output = adapted.text

        if adapted.applied:
            findings.emit(
                "ZM_ADAPTER_APPLIED", Category.SCRIPT, Severity.INFO,
                f"{output_name}: added {', '.join(adapted.applied)} for Black Ops II's zombie mode; "
                "runtime unverified",
                source_asset=output_name,
            )
        if adapted.removed_registrations:
            findings.emit(
                "ZM_UNAVAILABLE_WEAPON_REMOVED", Category.SCRIPT, Severity.INFO,
                f"{output_name}: registrations removed for weapons this map does not carry: "
                + ", ".join(adapted.removed_registrations),
                source_asset=output_name,
            )
        for anchor in adapted.missing:
            findings.emit(
                "ZM_ADAPTER_ANCHOR_MISSING", Category.SCRIPT, Severity.WARNING,
                f"{output_name}: could not find {anchor}; the zombie mode hooks tied to it were "
                "not added and the map may not start rounds",
                source_asset=output_name,
            )

    def _apply_map_patches(
        self,
        output_name: str,
        result: TranslationResult,
        context: ConversionContext,
        findings: FindingLog,
    ) -> None:
        """The documented fixes for this particular map, if it has any (`codport.gsc.map_patches`)."""
        from codport.gsc.map_patches import apply_script_patches

        patched = apply_script_patches(context.config.source_map, output_name, result.output)
        result.output = patched.text
        if patched.applied:
            findings.emit(
                "MAP_PATCH_APPLIED", Category.SCRIPT, Severity.INFO,
                f"{output_name}: {', '.join(patched.applied)}; runtime unverified",
                source_asset=output_name,
            )
        for why in patched.missing:
            findings.emit(
                "MAP_PATCH_ANCHOR_MISSING", Category.SCRIPT, Severity.WARNING,
                f"{output_name}: a fix for this map was not applied because its anchor was not found ({why})",
                source_asset=output_name,
            )

    def _output_name(self, script: CodirScript, context: ConversionContext) -> str:
        """
        Where the translated script goes in the BO2 zone project.

        **The directory structure is preserved, but the root may move.**

        Preserving the structure matters because Black Ops II's own maps keep
        those directories verbatim: dumping `mp_hijacked.ff` shows
        `script, maps/mp/mp_hijacked_fx.gsc` *and*
        `script, maps/mp/createfx/mp_hijacked_fx.gsc` side by side. Flattening
        to `maps/mp/<leaf>` collapses those two onto one path, and drops a
        `clientscripts/...csc` into `maps/mp/` where the client never looks.

        The root can still differ. Black Ops puts a zombie map's scripts at
        `maps/<map>.gsc` where Black Ops II wants `maps/mp/<map>.gsc`, and a
        script written to the source path is one the engine simply never calls.
        `script_path_rules` is the per-engine answer; see
        `codport.gsc.script_paths` for what the move is and how it was checked.
        """
        name = Path(script.name).as_posix().lstrip("/")
        return remap_path(name, self.plugin.script_path_rules())

    def _validate(
        self, converted: ConvertedScript, context: ConversionContext, findings: FindingLog
    ) -> None:
        if not context.config.validation.run_gsc_tool or converted.written_to is None:
            return

        ok, messages = validate_with_gsc_tool(
            converted.written_to, context.toolchain, context.workspace.converted
        )
        converted.validated = ok
        converted.validation_errors = messages

        if not ok:
            converted.confidence *= 0.4
            findings.emit(
                "SCR_SYNTAX_INVALID",
                Category.SCRIPT,
                Severity.ERROR,
                f"{converted.name}: translated script failed to compile",
                source_asset=converted.name,
                dest_asset=converted.output_name,
                likely_cause="The translation produced GSC that gsc-tool rejects.",
                suggested_fix="See the messages below; the source construct may need "
                              "a manual rewrite.",
                auto_repairable=False,
                detail={"errors": messages},
            )

    # ---- cross-checks ----------------------------------------------------

    def _aggregate(self, summary: ScriptConversionSummary, findings: FindingLog) -> None:
        for converted in summary.converted.values():
            if converted.translation is None:
                continue
            for call in converted.translation.calls_unsupported:
                summary.unsupported_calls[call] = summary.unsupported_calls.get(call, 0) + 1

        if summary.unsupported_calls:
            findings.emit(
                "SCR_UNSUPPORTED_SUMMARY",
                Category.SCRIPT,
                Severity.WARNING,
                f"{len(summary.unsupported_calls)} distinct calls have no Black Ops II "
                "equivalent",
                likely_cause="These builtins do not exist in Black Ops II.",
                suggested_fix="Each is listed in the Script Conversion report with the "
                              "file and line that uses it.",
                detail={"calls": summary.unsupported_calls},
            )

    def _check_asset_references(
        self,
        summary: ScriptConversionSummary,
        context: ConversionContext,
        findings: FindingLog,
    ) -> None:
        """
        Cross-check what scripts ask for against what survived.

        A script calling `precacheModel` on an asset that did not convert is a
        runtime error in-game. Catching it here is far cheaper than catching it
        by launching the map.
        """
        package = context.package
        if package is None:
            return

        have_models = set(package.models)
        # Every key/value an entity carries, so a lookup is checked against the key it uses --
        # in the source map, and in the port's entities where the entity stage replaced them.
        have_source = _entity_keys(package.entities)
        converted_entities = context.scratch.get("entities")
        have_port = _entity_keys(converted_entities.entities) if converted_entities is not None else have_source

        # A material a script names has to resolve against something the game
        # will actually have: one this port converts, one Black Ops II ships in
        # a fastfile loaded for every map, or one recovered as a per-map
        # interface asset. Nothing checked this before, and a map went out
        # naming a minimap that existed nowhere.
        database = context.bo2db
        shell = context.scratch.get("shell_assets")
        materials = context.scratch.get("material_converter")
        have_materials: set[str] = set(materials.converted) if materials else set()
        if database:
            have_materials |= set(database.linkable_materials)
            # The same reasoning for models. One the game itself ships is not a
            # missing asset: `tag_origin` is precached by almost every Call of
            # Duty map script and exists in Black Ops II, so requiring the port
            # to supply it blocks the build over something that was never wrong.
            have_models |= set(database.linkable_models)
        if shell is not None:
            have_materials |= set(shell.built)

        missing_models: list[str] = []
        missing_targets: list[str] = []
        never_existed: list[str] = []
        missing_materials: list[str] = []

        for converted in summary.converted.values():
            translation = converted.translation
            if translation is None:
                continue
            for model in translation.referenced_models:
                if model and model not in have_models and model not in missing_models:
                    missing_models.append(model)
            for lookup in translation.referenced_entities:
                if lookup in have_port:
                    continue
                bucket = missing_targets if lookup in have_source else never_existed
                if lookup not in bucket:
                    bucket.append(lookup)
            for material in translation.referenced_materials:
                if not material or not have_materials:
                    continue
                if material not in have_materials and material not in missing_materials:
                    missing_materials.append(material)

        if missing_materials:
            summary.missing_assets["materials"] = missing_materials
            findings.emit(
                "SCR_MISSING_MATERIAL",
                Category.DEPENDENCY,
                Severity.ERROR,
                f"scripts name {len(missing_materials)} materials that will not exist "
                "in Black Ops II",
                likely_cause=(
                    "The material is neither converted by this port nor shipped by "
                    "Black Ops II in a fastfile that a custom map can reach."
                ),
                suggested_fix=(
                    "Recover the image from the source game, substitute a stock "
                    "material, or remove the call. A material named by "
                    "setupMiniMap is not optional -- the engine builds a config "
                    "string from it and crashes if it is absent."
                ),
                auto_repairable=False,
                detail={"materials": missing_materials[:40]},
            )

        if missing_models:
            summary.missing_assets["models"] = missing_models
            findings.emit(
                "SCR_PRECACHE_MISSING_MODEL",
                Category.DEPENDENCY,
                Severity.ERROR,
                f"scripts precache {len(missing_models)} models that were not converted",
                likely_cause="The models were not in the source zone, or they failed "
                             "to convert.",
                suggested_fix="Supply the models, substitute stock Black Ops II ones, "
                              "or remove the precache calls.",
                auto_repairable=True,
                detail={"models": missing_models[:40]},
            )

        if missing_targets:
            summary.missing_assets["targetnames"] = missing_targets
            findings.emit(
                "SCR_MISSING_TARGETNAME",
                Category.DEPENDENCY,
                Severity.WARNING,
                f"scripts look up {len(missing_targets)} source entities (key=value) the port "
                "dropped",
                likely_cause="The source map has them; the entity conversion did not keep them.",
                suggested_fix="A getEnt on a missing entity returns undefined and "
                              "usually stalls the script that waits on it.",
                detail={"targetnames": missing_targets[:40]},
            )
        if never_existed:
            findings.emit(
                "SCR_LOOKUP_NOT_IN_SOURCE",
                Category.DEPENDENCY,
                Severity.INFO,
                f"scripts look up {len(never_existed)} entities (key=value) the source map never "
                "had either",
                likely_cause="A lookup left in code the source never reached, or an entity another "
                             "script spawns at runtime; the original behaves the same.",
                detail={"lookups": never_existed[:40]},
            )


def _entity_keys(entities) -> set[str]:
    """`key=value` for every key of every entity (the classname included)."""
    keys: set[str] = set()
    for e in entities:
        if e.classname:
            keys.add(f"classname={e.classname}")
        for key, value in e.keys.items():
            if isinstance(value, str) and value:
                keys.add(f"{key.lower()}={value}")
    return keys
