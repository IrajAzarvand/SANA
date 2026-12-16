#!/usr/bin/env python3
"""Root-only helpers for SANA systemd encrypted credentials.

This module deliberately treats credential payloads as data. It never sources,
executes, prints, or logs secret values.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

CREDENTIAL_NAME = "sana-secrets"
MAX_BYTES = 1024 * 1024


class SecretError(RuntimeError):
    pass


def require_root() -> None:
    if os.geteuid() != 0:
        raise SecretError("this operation requires root")


def check_path(path: Path, *, must_exist: bool = True) -> None:
    if path.is_symlink():
        raise SecretError(f"{path} is a symlink; refusing to follow it")
    if must_exist and not path.is_file():
        raise SecretError(f"{path} is not a regular file")
    if must_exist:
        info = path.stat()
        if info.st_uid != 0 or info.st_nlink != 1:
            raise SecretError(f"{path} has unsafe ownership or hard links")
        if stat.S_IMODE(info.st_mode) & 0o077:
            raise SecretError(f"{path} permissions must be 0600")


def private_workspace() -> Path:
    base = Path("/run")
    if not base.is_dir() or base.is_symlink():
        raise SecretError("/run is not a safe directory")
    path = Path(tempfile.mkdtemp(prefix="sana-secrets-", dir=base))
    os.chown(path, 0, 0)
    os.chmod(path, 0o700)
    return path


def run_creds(args: list[str]) -> None:
    try:
        completed = subprocess.run(
            ["systemd-creds", *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            check=False,
            text=True,
        )
    except OSError as exc:
        raise SecretError("could not execute systemd-creds") from exc
    if completed.returncode:
        # Never forward stderr: systemd/tool errors must not expose payload data.
        raise SecretError("systemd-creds operation failed")


def validate_payload(path: Path) -> None:
    data = path.read_bytes()
    if not data or len(data) > MAX_BYTES or b"\x00" in data:
        raise SecretError("credential payload is empty, oversized, or contains NUL")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SecretError("credential payload is not UTF-8") from exc

    seen: set[str] = set()
    for line_no, line in enumerate(text.splitlines(), 1):
        item = line.strip()
        if not item or item.startswith("#"):
            continue
        if "=" not in line:
            raise SecretError(f"invalid credential entry at line {line_no}")
        key, value = line.split("=", 1)
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", key) or key in seen:
            raise SecretError(f"invalid or duplicate credential key at line {line_no}")
        if len(value) > 8192 or "\n" in value or "\r" in value:
            raise SecretError(f"invalid credential value at line {line_no}")
        seen.add(key)


def fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_copy(source: Path, destination: Path) -> None:
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if destination.parent.is_symlink():
        raise SecretError("destination directory is a symlink")
    fd, temp_name = tempfile.mkstemp(prefix="." + destination.name + ".", dir=destination.parent)
    try:
        with os.fdopen(fd, "wb") as target, source.open("rb") as origin:
            shutil.copyfileobj(origin, target)
            target.flush()
            os.fsync(target.fileno())
        os.chmod(temp_name, 0o600)
        os.chown(temp_name, 0, 0)
        os.replace(temp_name, destination)
        fsync_dir(destination.parent)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def encrypt_file(source: Path, destination: Path, credential_name: str) -> None:
    check_path(source)
    validate_payload(source)
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if destination.exists() or destination.is_symlink():
        raise SecretError(f"{destination} already exists; refusing overwrite")
    workspace = private_workspace()
    try:
        encrypted = workspace / "credential.cred"
        run_creds(["--with-key=host", f"--name={credential_name}", "encrypt", str(source), str(encrypted)])
        if not encrypted.is_file() or encrypted.stat().st_size == 0:
            raise SecretError("systemd-creds did not produce a credential")
        decrypted = workspace / "roundtrip"
        run_creds([f"--name={credential_name}", "decrypt", str(encrypted), str(decrypted)])
        validate_payload(decrypted)
        if not __import__("hmac").compare_digest(source.read_bytes(), decrypted.read_bytes()):
            raise SecretError("credential round-trip integrity check failed")
        if __import__("hmac").compare_digest(source.read_bytes(), encrypted.read_bytes()):
            raise SecretError("encrypted credential unexpectedly matches plaintext")
        atomic_copy(encrypted, destination)
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def decrypt_to_runtime(source: Path, destination: Path, credential_name: str) -> None:
    check_path(source)
    if destination.exists() or destination.is_symlink():
        raise SecretError("runtime destination already exists; refusing overwrite")
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if destination.parent.is_symlink():
        raise SecretError("runtime directory is a symlink")
    workspace = private_workspace()
    try:
        plaintext = workspace / "plaintext"
        run_creds([f"--name={credential_name}", "decrypt", str(source), str(plaintext)])
        os.chmod(plaintext, 0o600)
        os.chown(plaintext, 0, 0)
        validate_payload(plaintext)
        atomic_copy(plaintext, destination)
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def migrate_legacy(legacy: Path, encrypted: Path, backup_dir: Path, credential_name: str) -> None:
    require_root()
    check_path(legacy)
    if encrypted.exists() or encrypted.is_symlink():
        raise SecretError("encrypted destination already exists; refusing migration")
    validate_payload(legacy)
    backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    if backup_dir.is_symlink():
        raise SecretError("backup directory is a symlink")
    os.chown(backup_dir, 0, 0)
    os.chmod(backup_dir, 0o700)

    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = backup_dir / f"secrets.env.legacy-{stamp}.cred"
    # First create and verify an encrypted recovery copy. The legacy file remains
    # untouched until both the recovery copy and final credential are verified.
    encrypt_file(legacy, backup, credential_name)
    try:
        encrypt_file(legacy, encrypted, credential_name)
        workspace = private_workspace()
        try:
            restored = workspace / "verify"
            run_creds([f"--name={credential_name}", "decrypt", str(encrypted), str(restored)])
            validate_payload(restored)
            if not __import__("hmac").compare_digest(legacy.read_bytes(), restored.read_bytes()):
                raise SecretError("final credential verification failed")
        finally:
            shutil.rmtree(workspace, ignore_errors=True)
    except Exception:
        try:
            encrypted.unlink()
        except FileNotFoundError:
            pass
        raise

    # Atomic rename is not possible across directories/filesystems; unlink only
    # after encrypted backup and final credential have both passed verification.
    legacy.unlink()
    fsync_dir(legacy.parent)
    print(f"Legacy secrets migrated. Encrypted recovery copy: {backup.name}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("encrypt", "decrypt"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--source", type=Path, required=True)
        cmd.add_argument("--destination", type=Path, required=True)
        cmd.add_argument("--credential-name", default=CREDENTIAL_NAME)
    migrate = sub.add_parser("migrate-legacy")
    migrate.add_argument("--legacy", type=Path, required=True)
    migrate.add_argument("--encrypted", type=Path, required=True)
    migrate.add_argument("--backup-dir", type=Path, required=True)
    migrate.add_argument("--credential-name", default=CREDENTIAL_NAME)
    args = parser.parse_args()
    try:
        require_root()
        if args.command == "encrypt":
            encrypt_file(args.source, args.destination, args.credential_name)
            print("Encrypted credential created and round-trip verified.")
        elif args.command == "decrypt":
            decrypt_to_runtime(args.source, args.destination, args.credential_name)
            print("Credential decrypted into the protected runtime directory.")
        else:
            migrate_legacy(args.legacy, args.encrypted, args.backup_dir, args.credential_name)
        return 0
    except (SecretError, OSError) as exc:
        print(f"sana_secrets: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
