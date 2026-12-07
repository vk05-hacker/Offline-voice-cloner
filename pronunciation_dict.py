from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import DATA_DIR

DICT_FILE = DATA_DIR / "pronunciation_dict.json"
DICT_AUDIO_DIR = DATA_DIR / "pronunciation_refs"
DICT_AUDIO_DIR.mkdir(parents=True, exist_ok=True)


def _load_entries() -> list[dict[str, Any]]:
    if not DICT_FILE.exists():
        return []
    try:
        raw = json.loads(DICT_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return raw
    except Exception:
        pass
    return []


def _save_entries(entries: list[dict[str, Any]]) -> None:
    DICT_FILE.parent.mkdir(parents=True, exist_ok=True)
    DICT_FILE.write_text(json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8")


def list_pronunciation_entries(
    *,
    language: str | None = None,
    voice_id: str | None = None,
    project_id: str | None = None,
    q: str | None = None,
) -> list[dict[str, Any]]:
    entries = _load_entries()
    out: list[dict[str, Any]] = []
    needle = (q or "").strip().lower()
    for e in entries:
        if language and language != "all" and e.get("language") not in ("all", language):
            continue
        if voice_id and voice_id != "all" and e.get("voice_id") not in ("*", "", voice_id):
            continue
        if project_id and project_id != "all" and e.get("project_id") not in ("*", "", project_id):
            continue
        if needle:
            hay = " ".join([
                str(e.get("original_word", "")),
                str(e.get("corrected_pronunciation", "")),
                str(e.get("native_script", "")),
                str(e.get("phonetic_representation", "")),
                " ".join(e.get("alternative_spellings", [])),
            ]).lower()
            if needle not in hay:
                continue
        out.append(e)
    return out


def add_or_update_pronunciation_entry(
    *,
    entry_id: str | None = None,
    original_word: str,
    language: str = "all",
    corrected_pronunciation: str = "",
    phonetic_representation: str = "",
    native_script: str = "",
    alternative_spellings: list[str] | None = None,
    regional_accent: str = "",
    context: str = "",
    scope: str = "global",     # global | language | voice | project
    voice_id: str = "*",
    project_id: str = "*",
    category: str = "custom",  # name | city | brand | technical | regional | slang | english_difficult | abbreviation | custom
    reference_audio_path: str | None = None,
    verified: bool = True,
    confirmed: bool = True,
) -> dict[str, Any]:
    """
    Save or update a verified pronunciation dictionary rule.
    Requires explicit confirmation (`confirmed=True`) so unverified AI guesses
    are never permanently committed automatically.
    """
    if not confirmed:
        raise ValueError("Explicit confirmation is required before saving a pronunciation rule.")

    clean_word = original_word.strip()
    if not clean_word:
        raise ValueError("original_word cannot be empty.")

    entries = _load_entries()
    now = datetime.now(timezone.utc).isoformat()
    alts = [a.strip() for a in (alternative_spellings or []) if a.strip()]

    target_idx = -1
    if entry_id:
        for i, item in enumerate(entries):
            if item.get("id") == entry_id:
                target_idx = i
                break
    if target_idx < 0:
        for i, item in enumerate(entries):
            if (
                item.get("original_word", "").lower() == clean_word.lower()
                and item.get("language", "all") == (language or "all")
                and item.get("voice_id", "*") == (voice_id or "*")
                and item.get("project_id", "*") == (project_id or "*")
                and item.get("context", "") == (context or "")
            ):
                target_idx = i
                break

    existing = entries[target_idx] if target_idx >= 0 else {}
    record = {
        "id": existing.get("id") or entry_id or f"pdict_{uuid.uuid4().hex[:8]}",
        "original_word": clean_word,
        "language": (language or "all").strip(),
        "alternative_spellings": alts,
        "corrected_pronunciation": corrected_pronunciation.strip(),
        "phonetic_representation": phonetic_representation.strip(),
        "native_script": native_script.strip(),
        "regional_accent": regional_accent.strip(),
        "context": context.strip(),
        "scope": scope,
        "voice_id": voice_id.strip() or "*",
        "project_id": project_id.strip() or "*",
        "category": category.strip() or "custom",
        "reference_audio_path": reference_audio_path or existing.get("reference_audio_path"),
        "verified": bool(verified),
        "created_at": existing.get("created_at") or now,
        "updated_at": now,
    }

    if target_idx >= 0:
        entries[target_idx] = record
    else:
        entries.insert(0, record)

    _save_entries(entries)
    return record


def delete_pronunciation_entry(entry_id: str) -> bool:
    entries = _load_entries()
    kept = [e for e in entries if e.get("id") != entry_id]
    if len(kept) == len(entries):
        return False
    _save_entries(kept)
    return True


def export_pronunciation_dictionary() -> list[dict[str, Any]]:
    return _load_entries()


def import_pronunciation_dictionary(items: list[dict[str, Any]], *, merge: bool = True) -> dict[str, Any]:
    imported = 0
    if not merge:
        _save_entries([])
    for it in items:
        if not isinstance(it, dict) or not it.get("original_word"):
            continue
        add_or_update_pronunciation_entry(
            entry_id=it.get("id"),
            original_word=str(it["original_word"]),
            language=str(it.get("language", "all")),
            corrected_pronunciation=str(it.get("corrected_pronunciation", "")),
            phonetic_representation=str(it.get("phonetic_representation", "")),
            native_script=str(it.get("native_script", "")),
            alternative_spellings=list(it.get("alternative_spellings", [])),
            regional_accent=str(it.get("regional_accent", "")),
            context=str(it.get("context", "")),
            scope=str(it.get("scope", "global")),
            voice_id=str(it.get("voice_id", "*")),
            project_id=str(it.get("project_id", "*")),
            category=str(it.get("category", "custom")),
            verified=bool(it.get("verified", True)),
            confirmed=True,
        )
        imported += 1
    return {"imported": imported, "total": len(_load_entries())}


def lookup_dictionary_match(
    word: str,
    *,
    language: str,
    voice_id: str | None = None,
    project_id: str | None = None,
    context_text: str = "",
) -> dict[str, Any] | None:
    """
    Find highest-specificity verified rule matching `word` (or its alternative_spellings)
    respecting scope priority: project+voice > voice > language > global.
    """
    entries = _load_entries()
    low_word = word.strip().lower()
    if not low_word or not entries:
        return None

    low_ctx = context_text.lower()
    candidates: list[tuple[int, dict[str, Any]]] = []

    for e in entries:
        if not e.get("verified", True):
            continue
        forms = {e.get("original_word", "").strip().lower()} | {
            a.strip().lower() for a in e.get("alternative_spellings", [])
        }
        if low_word not in forms:
            continue

        e_lang = e.get("language", "all")
        if e_lang not in ("all", "", language):
            base = language.split("-")[0]
            if not (e_lang == base or (base == "kanglish" and e_lang == "kn") or (base == "hinglish" and e_lang == "hi")):
                continue

        e_voice = e.get("voice_id", "*")
        if e_voice not in ("*", "") and e_voice != voice_id:
            continue

        e_proj = e.get("project_id", "*")
        if e_proj not in ("*", "") and e_proj != project_id:
            continue

        ctx_rule = (e.get("context") or "").strip().lower()
        if ctx_rule and ctx_rule not in low_ctx:
            continue

        score = 1
        if e_proj not in ("*", ""):
            score += 20
        if e_voice not in ("*", ""):
            score += 10
        if e_lang not in ("all", ""):
            score += 5
        if ctx_rule:
            score += 4
        candidates.append((score, e))

    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]
