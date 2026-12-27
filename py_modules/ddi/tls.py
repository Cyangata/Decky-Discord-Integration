"""
Cross-distro verified TLS/SSL helper for Decky Loader's PyInstaller runtime.

Decky Loader ships a PyInstaller-frozen Python/OpenSSL binary whose compiled-in
CA path often does not exist on Bazzite/Fedora or SteamOS/Arch. This module
explicitly discovers a real system PEM CA bundle and builds a strict TLS 1.2+
SSLContext (CERT_REQUIRED + hostname verification) without ever disabling SSL.
"""

from __future__ import annotations

import os
import ssl
from typing import List, Optional

CA_BUNDLE_CANDIDATES = (
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/certs/ca-bundle.crt",
    "/etc/ca-certificates/extracted/tls-ca-bundle.pem",
    "/etc/ssl/ca-bundle.pem",
    "/etc/pki/tls/cert.pem",
)

_CACHED_CA_BUNDLE: Optional[str] = None
_CA_SEARCHED: bool = False


def find_ca_bundle(force_refresh: bool = False) -> Optional[str]:
    """
    Locate a real PEM CA certificate bundle (> 2 KB with BEGIN CERTIFICATE)
    across Fedora/Bazzite, SteamOS/Arch, Debian/Ubuntu, and openSUSE.
    """
    global _CACHED_CA_BUNDLE, _CA_SEARCHED
    if _CA_SEARCHED and not force_refresh:
        return _CACHED_CA_BUNDLE

    candidates: List[str] = []
    env_ca = os.environ.get("SSL_CERT_FILE", "").strip()
    if env_ca:
        candidates.append(env_ca)
    candidates.extend(CA_BUNDLE_CANDIDATES)
    try:
        import certifi  # type: ignore

        c_path = certifi.where()
        if isinstance(c_path, str) and c_path:
            candidates.append(c_path)
    except Exception:
        pass

    seen: set[str] = set()
    found: Optional[str] = None
    for path in candidates:
        try:
            real = os.path.realpath(path)
            if real in seen or not os.path.isfile(real):
                continue
            seen.add(real)
            st = os.stat(real)
            if st.st_size < 256:
                continue
            with open(real, "rb") as fp:
                head = fp.read(8192)
            if b"BEGIN CERTIFICATE" in head and b"END CERTIFICATE" in head:
                found = real
                break
        except OSError:
            continue

    _CACHED_CA_BUNDLE = found
    _CA_SEARCHED = True
    return found


def build_verified_ssl_context() -> ssl.SSLContext:
    """Create a strictly verified TLS 1.2+ SSLContext using the discovered CA bundle."""
    cafile = find_ca_bundle()
    ctx = (
        ssl.create_default_context(cafile=cafile)
        if cafile
        else ssl.create_default_context()
    )
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    if hasattr(ssl, "TLSVersion"):
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx
