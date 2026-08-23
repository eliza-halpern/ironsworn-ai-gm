"""
ruleir.loader — load a Rule IR and its characters from disk.

Also composes overlays. A system definition ships as up to three files:

    <system>.canonical.ruleir.json   what the rulebook says
    <system>.house.ruleir.json       deliberate rules variants
    <system>.guards.ruleir.json      agent-behaviour constraints

Only the canonical layer is a falsifiable claim about the book, and it is the
only layer an extraction is scored against. Keeping them in separate files is
what stops house tuning from being mistaken for a misreading — see
docs/roadmap/02-phase-1-rule-ir.md and docs/roadmap/decisions.md.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any, Dict, List, Optional

from ruleir.schema import Layer, Move, RuleIR, Table
from ruleir.sheet import Asset, Item, Sheet

__all__ = ["load_ir", "load_system", "load_character", "load_characters", "SYSTEMS_DIR"]

SYSTEMS_DIR = Path(__file__).resolve().parent.parent / "systems"


def load_ir(path: Path | str) -> RuleIR:
    """
    Load and validate one IR file.

    If a sibling ``moves/`` directory exists, its ``*.json`` files are merged in
    first. Moves are split by category there purely for readability — a single
    file holding all 35 is unreviewable — and the split has no meaning to the
    format itself.
    """
    path = Path(path)
    with path.open(encoding="utf-8") as f:
        data = json.load(f)

    moves_dir = path.parent / "moves"
    if moves_dir.is_dir():
        for part in sorted(moves_dir.glob("*.json")):
            with part.open(encoding="utf-8") as f:
                fragment = json.load(f)
            data.setdefault("moves", []).extend(fragment.get("moves", []))
            data.setdefault("tables", []).extend(fragment.get("tables", []))

    return RuleIR.model_validate(data)


def load_system(system_id: str, layers: Optional[List[str]] = None,
                systems_dir: Optional[Path] = None) -> RuleIR:
    """
    Load a system, composing the requested layers over the canonical base.

    Defaults to canonical only — the strict reading of the book. Pass
    ``["canonical", "house", "guards"]`` for the engine's full play experience.
    """
    layers = layers or ["canonical"]
    root = Path(systems_dir or SYSTEMS_DIR) / system_id

    if "canonical" not in layers:
        raise ValueError("the canonical layer is required as the base")

    base = load_ir(root / f"{system_id}.canonical.ruleir.json")
    for layer in layers:
        if layer == "canonical":
            continue
        overlay_path = root / f"{system_id}.{layer}.ruleir.json"
        if overlay_path.exists():
            base = _apply_overlay(base, load_ir(overlay_path))
    return base


def _apply_overlay(base: RuleIR, overlay: RuleIR) -> RuleIR:
    """
    Merge an overlay onto a base IR.

    Moves and tables are replaced by id, so an overlay restates only what it
    changes. The result is re-validated, which catches an overlay referencing a
    move that neither layer defines.
    """
    data = base.model_dump(mode="json")

    for collection, items in (("moves", overlay.moves), ("tables", overlay.tables)):
        by_id: Dict[str, Any] = {item["id"]: item for item in data[collection]}
        for item in items:
            by_id[item.id] = item.model_dump(mode="json")
        data[collection] = list(by_id.values())

    if overlay.resolution:
        by_id = {p["id"]: p for p in data["resolution"]}
        for profile in overlay.resolution:
            by_id[profile.id] = profile.model_dump(mode="json")
        data["resolution"] = list(by_id.values())

    return RuleIR.model_validate(data)


# ── characters ──────────────────────────────────────────────────────

def load_character(ir: RuleIR, path: Path | str,
                   rng: Optional[random.Random] = None) -> Sheet:
    """
    Build a Sheet from a character file, validated against the system's schema.

    Unknown stats, resources or conditions raise rather than being silently
    dropped — a typo in a fixture should fail loudly, not produce a character
    that quietly rolls +0.
    """
    path = Path(path)
    with path.open(encoding="utf-8") as f:
        data = json.load(f)

    sheet = Sheet(ir.sheet, name=data.get("name", path.stem), rng=rng)

    known_stats = set(ir.sheet.stat_ids())
    for key, value in data.get("stats", {}).items():
        if key not in known_stats:
            raise ValueError(f"{path.name}: unknown stat {key!r}")
        sheet.stats[key] = value

    known_resources = set(ir.sheet.resource_ids())
    for key, value in data.get("resources", {}).items():
        if key not in known_resources:
            raise ValueError(f"{path.name}: unknown resource {key!r}")
        sheet.resources[key] = value

    for condition in data.get("conditions", []):
        sheet.add_condition(condition)

    for key, value in data.get("flags", {}).items():
        sheet.set_flag(key, value)

    for asset in data.get("assets", []):
        sheet.add_asset(Asset(**asset))

    known_containers = {c.id for c in ir.sheet.containers}
    for container, items in data.get("containers", {}).items():
        if container not in known_containers:
            raise ValueError(f"{path.name}: unknown container {container!r}")
        for item in items:
            sheet.add_item(container, Item(**item))

    sheet.xp_earned = data.get("xp_earned", 0)
    sheet.xp_spent = data.get("xp_spent", 0)

    for ttype, bucket in data.get("tracks", {}).items():
        for track in bucket:
            created = sheet.add_track(ttype, track["name"], track["rank"])
            created.ticks = min(track.get("ticks", 0), created.max_ticks)

    return sheet


def load_characters(ir: RuleIR, system_id: str = "ironsworn",
                    systems_dir: Optional[Path] = None,
                    rng: Optional[random.Random] = None) -> Dict[str, Sheet]:
    """Load every character fixture for a system, keyed by file stem."""
    root = Path(systems_dir or SYSTEMS_DIR) / system_id / "characters"
    return {p.stem: load_character(ir, p, rng) for p in sorted(root.glob("*.json"))}
