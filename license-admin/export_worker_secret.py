#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Print PKCS#8 DER private-key bytes as base64 for `wrangler secret put` input."""
import argparse
import base64
from pathlib import Path
from cryptography.hazmat.primitives import serialization


def main():
    parser = argparse.ArgumentParser(description="Export Cloudflare Ed25519 signing secret (base64 PKCS#8 DER)")
    parser.add_argument("pem", type=Path, help="Admin-only Ed25519 private key PEM path")
    args = parser.parse_args()
    key = serialization.load_pem_private_key(args.pem.read_bytes(), password=None)
    der = key.private_bytes(
        serialization.Encoding.DER,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    print(base64.b64encode(der).decode("ascii"))

if __name__ == "__main__":
    main()
