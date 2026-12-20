"""Static APK analysis without running anything: package, permissions, sha256."""
from __future__ import annotations

import hashlib
import io
import re
import zipfile

MAX_MANIFEST = 5 * 1024 * 1024  # zip-bomb guard for the manifest
DANGEROUS = {
    "READ_SMS", "RECEIVE_SMS", "SEND_SMS", "RECEIVE_MMS", "BIND_ACCESSIBILITY_SERVICE",
    "REQUEST_INSTALL_PACKAGES", "SYSTEM_ALERT_WINDOW", "READ_CONTACTS", "CALL_PHONE",
    "READ_CALL_LOG", "READ_PHONE_STATE", "BIND_NOTIFICATION_LISTENER_SERVICE",
    "QUERY_ALL_PACKAGES", "PROCESS_OUTGOING_CALLS", "BIND_DEVICE_ADMIN", "ANSWER_PHONE_CALLS",
    "WRITE_SETTINGS", "READ_PHONE_NUMBERS",
}
_ANDROID_NS = "{http://schemas.android.com/apk/res/android}"


def is_apk(data: bytes) -> bool:
    if data[:2] != b"PK":
        return False
    try:
        return "AndroidManifest.xml" in zipfile.ZipFile(io.BytesIO(data)).namelist()
    except zipfile.BadZipFile:
        return False


def analyze(data: bytes) -> dict:
    info = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "package": None,
            "permissions": [], "dangerous": [], "error": None}
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        zi = zf.getinfo("AndroidManifest.xml")
        if zi.file_size > MAX_MANIFEST:
            info["error"] = "manifest_too_large"
            return info
        manifest = zf.read(zi)
    except (zipfile.BadZipFile, KeyError, RuntimeError, OSError):
        info["error"] = "not_apk"
        return info
    perms: set[str] = set()
    pkg = None
    try:
        from pyaxmlparser.axmlprinter import AXMLPrinter

        xml = AXMLPrinter(manifest).get_xml_obj()
        pkg = xml.get("package")
        for el in xml.iter():
            tag = el.tag if isinstance(el.tag, str) else ""
            if tag.startswith("uses-permission"):
                name = el.get(_ANDROID_NS + "name")
                if name:
                    perms.add(name)
            p = el.get(_ANDROID_NS + "permission") if tag else None
            if p:
                perms.add(p)
    except Exception:  # noqa: BLE001 - fall back to string scan of the binary XML
        pass
    if not perms:
        txt = manifest.decode("utf-16le", errors="ignore") + manifest.decode("latin-1", errors="ignore")
        perms |= set(re.findall(r"android\.permission\.[A-Z_]+", txt))
    short = sorted({p.split(".")[-1] for p in perms})
    info.update(package=pkg, permissions=short, dangerous=[p for p in short if p in DANGEROUS])
    return info
