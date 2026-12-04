"""
The automatic repair engine.

Rules subscribe to finding codes and attempt a fix. Three constraints keep this
from doing more harm than good:

**Every repair is logged.** A rule records an attempt on the finding it acted
on, so the audit trail lives with the problem rather than in a separate file.

**Repairs must be safe.** A rule that cannot fix something without guessing at
intent declines instead. Dropping a broken asset from the zone is safe -- the
build then succeeds and the loss is reported. Inventing a replacement texture
is not.

**Repairs must be idempotent.** The loop calls rules again on the next pass.
A rule that "fixes" the same thing forever would spin the loop to its budget
and report progress that never happened, so each rule checks whether its change
is already in place.
"""

from __future__ import annotations

from pathlib import Path

from codport.bo2.schema import AssetType
from codport.core.errors import Finding, FindingLog, RepairOutcome
from codport.core.interfaces import ConversionContext, IRepairRule


#: Asset types a failed link must never be "repaired" by dropping.
UNDROPPABLE_TYPES = frozenset({"localize", "rawfile", "script", "scriptparsetree", "sound", "soundbank"})


class DropMissingZoneAsset(IRepairRule):
    """
    Remove a listed asset whose file was never written.

    Safe: the map loses that asset either way. The difference is that dropping
    it lets the build finish and the loss be reported, rather than failing the
    whole link.
    """

    name = "drop_missing_zone_asset"
    handles = (
        "LINK_MISSING_ASSET",
        "ZONE_ASSET_NOT_WRITTEN",
        "MDL_LOAD_FAILED",
        "LINK_ASSET_LOAD_FAILED",
    )

    def repair(self, finding: Finding, context: ConversionContext) -> bool:
        zone = context.scratch.get("zone_file")
        name = finding.source_asset or finding.detail.get("name")
        if zone is None or not name:
            return False
        # Never the map's strings, scripts or sounds: without them every prompt reads as a raw key
        # (zombie_coast v90 lost its whole localize file to one malformed line and still "built").
        # The link fails instead, and the finding says why.
        if str(finding.detail.get("type") or "").lower() in UNDROPPABLE_TYPES:
            return False

        # The same link failure reports a missing texture and then the material that needed it.
        # When the texture was just recovered, the next link loads the material: dropping it here
        # threw away zombie_coast's effect materials one pass after their images arrived.
        recovered = context.scratch.get("recovered_texture_materials") or {}
        if recovered.get(name) == getattr(context, "iteration", None):
            return False

        before = len(zone.entries)
        zone.entries = [e for e in zone.entries if e.name != name]
        if len(zone.entries) == before:
            return False

        zone.write(context.workspace.zone_source)
        finding.record(
            self.name,
            RepairOutcome.REPAIRED,
            f"removed {name!r} from the zone; the map builds without it",
            context.iteration,
        )
        return True


class ReferenceIndirectAsset(IRepairRule):
    """
    Turn an unresolvable indirect reference into an explicit zone reference.

    The asset then resolves from the game's own fastfiles at link time instead
    of being expected in ours.
    """

    name = "reference_indirect_asset"
    handles = ("LINK_MISSING_INDIRECT", "MAT_TECHSET_UNRESOLVED")

    def repair(self, finding: Finding, context: ConversionContext) -> bool:
        zone = context.scratch.get("zone_file")
        name = finding.source_asset or finding.detail.get("name")
        raw_type = finding.detail.get("type", "techniqueset")
        if zone is None or not name:
            return False

        try:
            asset_type = AssetType(raw_type)
        except ValueError:
            return False

        if not self._bo2_can_supply(asset_type, name, context):
            # Referencing an asset Black Ops II does not contain produces a
            # reference the linker cannot resolve, which fails the build just
            # as hard as the original problem. Decline and let the drop rule
            # deal with it.
            finding.record(
                self.name,
                RepairOutcome.NOT_POSSIBLE,
                f"Black Ops II does not contain {asset_type} {name!r}, so it cannot "
                "be referenced",
                context.iteration,
            )
            return False

        existing = next(
            (e for e in zone.entries if e.name == name and e.asset_type is asset_type), None
        )
        if existing is not None and existing.reference:
            # Already a reference: nothing further this rule can do.
            finding.record(
                self.name,
                RepairOutcome.NOT_POSSIBLE,
                "already listed as a reference; the game fastfile does not define it",
                context.iteration,
            )
            return False

        if existing is not None:
            existing.reference = True
        else:
            zone.add(asset_type, name, reference=True, comment="added by repair")

        zone.write(context.workspace.zone_source)
        finding.record(
            self.name,
            RepairOutcome.REPAIRED,
            f"listed {asset_type} {name!r} as a reference to the game's own copy",
            context.iteration,
        )
        return True

    def _bo2_can_supply(
        self, asset_type: AssetType, name: str, context: ConversionContext
    ) -> bool:
        """
        Will the linker be able to resolve a reference to this asset?

        Only true for assets contained in the fastfiles loaded at link time.
        `$`-prefixed names are engine-generated and always available.
        """
        if name.startswith("$"):
            return True

        database = context.bo2db
        if database is None:
            return False

        if asset_type is AssetType.IMAGE:
            return name in database.stock_images
        if asset_type is AssetType.MATERIAL:
            return name in database.linkable_materials
        if asset_type is AssetType.TECHNIQUE_SET:
            return database.has_techset(name)
        # For asset types we have not learned, assume not rather than risk an
        # unresolvable reference.
        return False


class FixZoneName(IRepairRule):
    """Force the zone name back to 'mod'."""

    name = "fix_zone_name"
    handles = ("ZONE_NAME", "ZONE_NAME_MISMATCH")

    def repair(self, finding: Finding, context: ConversionContext) -> bool:
        config = context.workspace.config
        # A usermap is supposed to be named after the map; forcing it to "mod"
        # would break the very thing that makes it loadable.
        if config.build.package_as == "usermap":
            return False
        if config.build.zone_name == "mod":
            return False

        previous = config.build.zone_name
        config.build.zone_name = "mod"
        context.workspace.save()

        zone = context.scratch.get("zone_file")
        if zone is not None:
            zone.zone_name = "mod"
            zone.write(context.workspace.zone_source)

        finding.record(
            self.name,
            RepairOutcome.REPAIRED,
            f"renamed the zone from {previous!r} to 'mod'",
            context.iteration,
        )
        return True


class UnembedTechsets(IRepairRule):
    """
    Convert embedded technique sets to references.

    This one prevents a silent failure: an embedded shared techset overrides
    the game's own copy globally and black-screens the menu with an empty log.
    """

    name = "unembed_techsets"
    handles = ("ZONE_EMBEDDED_TECHSET",)

    def repair(self, finding: Finding, context: ConversionContext) -> bool:
        zone = context.scratch.get("zone_file")
        if zone is None:
            return False

        # Map-local technique sets the runtime resolver embedded must stay embedded:
        # turning one back into a reference points world surfaces at a shader no
        # loaded zone contains, which is how the world rendered as a black void.
        resolution = context.scratch.get("techset_resolution")
        justified = set(getattr(resolution, "embedded", None) or ())

        changed = 0
        for entry in zone.entries:
            if entry.name in justified:
                continue
            if entry.asset_type is AssetType.TECHNIQUE_SET and not entry.reference:
                entry.reference = True
                entry.comment = "reference: embedding would override the game's copy"
                changed += 1

        if not changed:
            return False

        zone.write(context.workspace.zone_source)
        finding.record(
            self.name,
            RepairOutcome.REPAIRED,
            f"converted {changed} technique sets from embedded to referenced",
            context.iteration,
        )
        return True


class ReencodeTexture(IRepairRule):
    """Re-encode a texture that ImageConverter rejected, as DXT5."""

    name = "reencode_texture"
    handles = ("IMG_BAD_IWI_FORMAT", "IMG_CONVERSION_FAILED", "IMG_ENCODE_FAILED")

    def repair(self, finding: Finding, context: ConversionContext) -> bool:
        from codport.codir.image import PixelFormat
        from codport.formats.dds import ensure_block_compressed

        name = finding.source_asset
        package = context.package
        if not name or package is None:
            return False

        image = package.images.get(name)
        if image is None or not image.file_path:
            return False

        source = Path(image.file_path)
        if not source.is_file():
            return False

        staging = context.workspace.converted / "textures"
        staging.mkdir(parents=True, exist_ok=True)
        dds = staging / f"{name}.dds"

        ok, message = ensure_block_compressed(source, dds, PixelFormat.DXT5)
        if not ok:
            finding.record(self.name, RepairOutcome.FAILED, message, context.iteration)
            return False

        tc = context.toolchain
        if not tc.image_converter.available:
            finding.record(
                self.name, RepairOutcome.NOT_POSSIBLE,
                "ImageConverter is not configured", context.iteration,
            )
            return False

        tc.runner.run(
            [tc.image_converter.require(), "--t6", dds],
            cwd=staging, timeout=300, label=f"repair_iwi_{name}",
        )
        produced = dds.with_suffix(".iwi")
        if not produced.is_file():
            finding.record(
                self.name, RepairOutcome.FAILED,
                "ImageConverter still produced no IWI", context.iteration,
            )
            return False

        destination = context.workspace.zone_raw / "images" / f"{name}.iwi"
        destination.parent.mkdir(parents=True, exist_ok=True)
        produced.replace(destination)

        finding.record(
            self.name, RepairOutcome.REPAIRED,
            f"re-encoded as DXT5 ({message})", context.iteration,
        )
        return True


class ReferenceUnresolvedTexture(IRepairRule):
    """
    Resolve a material's missing image from the game instead of from our zone.

    Safe when the image is one Black Ops II already has -- engine-generated
    images (`$white`, `$default`) always are. For anything else the rule checks
    the learned stock-image set first and declines rather than silently
    substituting a different texture that happens to share a name.
    """

    name = "reference_unresolved_texture"
    handles = ("MAT_TEXTURE_UNRESOLVED",)

    def repair(self, finding: Finding, context: ConversionContext) -> bool:
        zone = context.scratch.get("zone_file")
        image = finding.detail.get("image")
        material = finding.detail.get("name")
        if zone is None or not image:
            return False

        engine_generated = image.startswith("$")
        database = context.bo2db
        in_stock = bool(database and image in database.stock_images)

        if not (engine_generated or in_stock):
            finding.record(
                self.name,
                RepairOutcome.NOT_POSSIBLE,
                f"{image!r} is not an engine image and Black Ops II has no texture "
                "of that name; substituting a different one would change how the "
                "surface looks",
                context.iteration,
            )
            return False

        existing = next(
            (e for e in zone.entries
             if e.name == image and e.asset_type is AssetType.IMAGE),
            None,
        )
        if existing is not None and existing.reference:
            return False

        if existing is not None:
            existing.reference = True
        else:
            zone.add(
                AssetType.IMAGE, image, reference=True,
                comment="resolved from the game's own fastfiles",
            )

        zone.write(context.workspace.zone_source)
        finding.record(
            self.name,
            RepairOutcome.REPAIRED,
            f"image {image!r} needed by {material!r} is now referenced from the game",
            context.iteration,
        )
        return True


class RecoverTextureFromSourceArchives(IRepairRule):
    """
    Build a material's missing image from the source game's own loose archives.

    Black Ops keeps many textures outside a map's fastfile, in `main/*.iwd` zip archives:
    zombie_coast's four snow and water effect textures are in `iw_04.iwd`, and without them its
    link failed outright. The map shell already recovers its minimap and loading screen from
    there. Recovering the image keeps the material, where the rules after this one would
    reference a texture Black Ops II does not have or drop the material entirely.
    """

    name = "recover_texture_from_source_archives"
    handles = ("MAT_TEXTURE_UNRESOLVED",)

    def repair(self, finding: Finding, context: ConversionContext) -> bool:
        zone = context.scratch.get("zone_file")
        image = finding.detail.get("image")
        material = finding.detail.get("name")
        if zone is None or not image or str(image).startswith("$"):
            return False

        from codport.codir.image import CodirImage, Semantic
        from codport.convert.images import ImageConverter
        from codport.convert.map_shell import recover_source_image, source_archives

        archives = source_archives(context)
        dds = (
            recover_source_image(image, archives, context.workspace.path("recovered_images"), context)
            if archives
            else None
        )
        if dds is None:
            finding.record(
                self.name,
                RepairOutcome.NOT_POSSIBLE,
                f"{image!r} is not in the extracted dump or the source game's loose archives",
                context.iteration,
            )
            return False

        converted = ImageConverter().convert(
            CodirImage(
                name=image,
                source_game=context.workspace.config.source_game,
                source_path=str(dds),
                file_path=str(dds),
                semantic=Semantic.UNKNOWN,
                byte_size=dds.stat().st_size,
            ),
            context,
        )
        if converted.value is None or not converted.value.iwi_path:
            finding.record(
                self.name,
                RepairOutcome.NOT_POSSIBLE,
                f"{image!r} was found in the source archives but could not be converted",
                context.iteration,
            )
            return False

        existing = next(
            (e for e in zone.entries if e.name == image and e.asset_type is AssetType.IMAGE), None
        )
        if existing is None:
            zone.add(AssetType.IMAGE, image, comment="recovered from the source game's loose archives")
        else:
            existing.reference = False
        # Tells the drop rule not to remove this material over the same, now-fixed, link failure.
        context.scratch.setdefault("recovered_texture_materials", {})[material] = getattr(context, "iteration", None)
        zone.write(context.workspace.zone_source)
        finding.record(
            self.name,
            RepairOutcome.REPAIRED,
            f"image {image!r} needed by {material!r} was recovered from the source game's archives",
            context.iteration,
        )
        return True


class DropUnresolvableMaterial(IRepairRule):
    """
    Last resort for a material whose texture cannot be resolved at all.

    Dropping it lets the rest of the map build. Models that used it lose their
    surface, which is reported -- a visible gap beats a failed link.
    """

    name = "drop_unresolvable_material"
    handles = ("MAT_TEXTURE_UNRESOLVED",)

    def repair(self, finding: Finding, context: ConversionContext) -> bool:
        zone = context.scratch.get("zone_file")
        material = finding.detail.get("name")
        if zone is None or not material:
            return False

        before = len(zone.entries)
        zone.entries = [
            e for e in zone.entries
            if not (e.name == material and e.asset_type is AssetType.MATERIAL)
        ]
        if len(zone.entries) == before:
            return False

        zone.write(context.workspace.zone_source)
        finding.record(
            self.name,
            RepairOutcome.REPAIRED,
            f"dropped material {material!r}; surfaces using it will render untextured",
            context.iteration,
        )
        return True


class DropMissingPrecache(IRepairRule):
    """
    Comment out precache calls for assets that did not survive.

    Safe because the alternative is a runtime script error that stops the
    map's initialisation dead. The commented line stays visible in the output
    so the loss is obvious to anyone reading it.
    """

    name = "drop_missing_precache"
    handles = ("SCR_PRECACHE_MISSING_MODEL",)

    def repair(self, finding: Finding, context: ConversionContext) -> bool:
        scripts = context.scratch.get("scripts")
        missing = set(finding.detail.get("models") or [])
        if scripts is None or not missing:
            return False

        changed = 0
        recompile: list[str] = []
        for converted in scripts.converted.values():
            path = converted.written_to
            if path is None or not path.is_file():
                continue

            # The compile step replaces zone_raw's source with bytecode and keeps the
            # source in scripts_src; edit that copy and put it back for a recompile
            # (Five Nights, 2026-10-04: the rule found nothing to edit in bytecode).
            mirror = context.workspace.path("scripts_src") / converted.output_name
            if b"\x00" in path.read_bytes()[:4096] and mirror.is_file():
                text = mirror.read_text(encoding="utf-8", errors="replace")
            else:
                text = path.read_text(encoding="utf-8", errors="replace")
            lines = text.splitlines()
            edited = False

            for index, line in enumerate(lines):
                stripped = line.strip()
                if stripped.startswith("//"):
                    continue
                if "precachemodel" not in stripped.lower():
                    continue
                if any(f'"{m}"' in line for m in missing):
                    indent = line[: len(line) - len(line.lstrip())]
                    lines[index] = (
                        f"{indent}// codport: model was not converted -- "
                        f"{stripped}"
                    )
                    edited = True
                    changed += 1

            if edited:
                text = "\n".join(lines) + "\n"
                path.write_text(text, encoding="utf-8")
                if mirror.is_file():
                    mirror.write_text(text, encoding="utf-8")
                recompile.append(converted.output_name)

        if not changed:
            return False

        # The build links zone_raw as it stands and compiles nothing, so the edited
        # source must become bytecode again here or the zone carries source text.
        if recompile:
            from codport.gsc.compiler import GscCompiler

            GscCompiler(context.toolchain).compile_tree(
                context.workspace.zone_raw, recompile, context.findings,
                src_mirror=context.workspace.path("scripts_src"),
            )

        finding.record(
            self.name,
            RepairOutcome.REPAIRED,
            f"commented out {changed} precache calls for models that did not convert",
            context.iteration,
        )
        return True


#: Registered rules, in the order they are offered a finding.
RULES: tuple[IRepairRule, ...] = (
    FixZoneName(),
    UnembedTechsets(),
    ReferenceIndirectAsset(),
    # Recovering the real image comes before referencing or dropping it.
    RecoverTextureFromSourceArchives(),
    ReferenceUnresolvedTexture(),
    ReencodeTexture(),
    DropMissingPrecache(),
    # Dropping assets is last: every rule above tries to keep them.
    DropUnresolvableMaterial(),
    DropMissingZoneAsset(),
)


class RepairEngine:
    """Applies repair rules to a set of findings."""

    def __init__(self, rules: tuple[IRepairRule, ...] = RULES) -> None:
        self.rules = rules
        self.total_repaired = 0

    def run(self, findings: FindingLog, context: ConversionContext) -> int:
        """
        Attempt every repairable finding once. Returns how many were fixed.

        Findings already marked repaired are skipped, which is what stops the
        loop from re-fixing the same thing and reporting phantom progress.
        """
        repaired = 0

        for finding in findings:
            if finding.repaired or not finding.auto_repairable:
                continue
            # A finding that has already been attempted several times is not
            # going to start working; stop burning iterations on it.
            if finding.attempts >= 3:
                continue

            for rule in self.rules:
                if not rule.applies_to(finding):
                    continue
                try:
                    if rule.repair(finding, context):
                        repaired += 1
                        break
                except Exception as exc:
                    finding.record(
                        rule.name,
                        RepairOutcome.FAILED,
                        f"{type(exc).__name__}: {exc}",
                        context.iteration,
                    )
            else:
                # No rule claimed it; record that so the report can say why.
                if not finding.repair_history:
                    finding.record(
                        "none",
                        RepairOutcome.NOT_POSSIBLE,
                        "no repair rule handles this finding code",
                        context.iteration,
                    )

        self.total_repaired += repaired
        return repaired
