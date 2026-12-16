"""Secret masking and preservation for Wi-Fi passphrases (AP `wifi`, station `uplink` and router `iot`)."""
from __future__ import annotations

import copy
from typing import Any

from ..core.document import merge_patch


SECRET_SECTIONS = ("wifi", "uplink", "iot")


def _iter_secret_sections(doc: Any):
    """Yield (mode, section key, section) for every profile section that may hold a passphrase."""
    if not isinstance(doc, dict):
        return
    profiles = doc.get("profiles")
    if not isinstance(profiles, dict):
        return
    for mode, profile in profiles.items():
        if not isinstance(profile, dict):
            continue
        for key in SECRET_SECTIONS:
            if isinstance(profile.get(key), dict):
                yield mode, key, profile[key]


def _drop_open_network_passphrases(doc: Any) -> None:
    """An open network has no passphrase; drop a leftover one instead of failing validation."""
    for _, _, section in _iter_secret_sections(doc):
        if section.get("security") == "open":
            section.pop("passphrase", None)


def mask_secrets(doc: dict) -> dict:
    """Return a copy safe for API responses: passphrases replaced with psk_set."""
    masked = copy.deepcopy(doc)
    for _, _, section in _iter_secret_sections(masked):
        if "passphrase" in section:
            secret = section.pop("passphrase")
            section["psk_set"] = bool(secret)
    return masked


def strip_masked_markers(doc: Any) -> Any:
    """Remove read-only psk_set markers if a client echoed back a masked config."""
    cleaned = copy.deepcopy(doc)
    for _, _, section in _iter_secret_sections(cleaned):
        section.pop("psk_set", None)
    return cleaned


def apply_config_input(current: dict, payload: Any, *, replace: bool = False) -> Any:
    """Merge a patch or prepare a replacement document while preserving unchanged secrets."""
    cleaned = strip_masked_markers(payload)
    if not isinstance(cleaned, dict):
        return cleaned
    if not replace:
        result = merge_patch(current, cleaned)
        _drop_open_network_passphrases(result)
        return result

    result = copy.deepcopy(cleaned)
    current_profiles = current.get("profiles", {}) if isinstance(current, dict) else {}
    for mode, key, section in _iter_secret_sections(result):
        if "passphrase" in section or section.get("security") == "open":
            continue
        old_profile = current_profiles.get(mode)
        if isinstance(old_profile, dict) and isinstance(old_profile.get(key), dict):
            old_secret = old_profile[key].get("passphrase")
            if old_secret is not None:
                section["passphrase"] = old_secret
    _drop_open_network_passphrases(result)
    return result


def is_profile_using_default_passphrase(doc: dict, default_doc: dict, mode: str) -> bool:
    """True when the specified profile still uses the factory default Wi-Fi passphrase."""
    cur_wifi = (doc.get("profiles") or {}).get(mode, {}).get("wifi")
    def_wifi = (default_doc.get("profiles") or {}).get(mode, {}).get("wifi")
    if not isinstance(cur_wifi, dict) or not isinstance(def_wifi, dict):
        return False
    cur_psk = cur_wifi.get("passphrase")
    def_psk = def_wifi.get("passphrase")
    return isinstance(cur_psk, str) and isinstance(def_psk, str) and cur_psk == def_psk


def default_passphrase_profiles(doc: dict, default_doc: dict) -> dict[str, bool]:
    """Return a per-profile map indicating which profiles still use the factory Wi-Fi passphrase."""
    return {
        mode: is_profile_using_default_passphrase(doc, default_doc, mode)
        for mode, key, _ in _iter_secret_sections(default_doc)
        if key == "wifi"  # the station uplink is someone else's network and has no factory passphrase
    }


def is_using_default_passphrase(doc: dict, default_doc: dict) -> bool:
    """True when the active profile still uses the factory default Wi-Fi passphrase."""
    mode = doc.get("active_mode")
    if not isinstance(mode, str):
        return False
    return is_profile_using_default_passphrase(doc, default_doc, mode)
