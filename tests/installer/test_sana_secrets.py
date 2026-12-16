#!/usr/bin/env python3
"""Root-only unit tests for scripts/sana_secrets.py."""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("sana_secrets", ROOT / "scripts" / "sana_secrets.py")
secrets = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(secrets)


class EncryptedSecretsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        fake = self.bin / "systemd-creds"
        fake.write_text("""#!/usr/bin/env python3
import os, pathlib, sys
args = sys.argv[1:]
command = "encrypt" if "encrypt" in args else "decrypt"
if command == "decrypt" and os.environ.get("SANA_FAKE_FAIL_DECRYPT_MARKER"):
    marker = pathlib.Path(os.environ["SANA_FAKE_FAIL_DECRYPT_MARKER"])
    count = int(marker.read_text()) if marker.exists() else 0
    marker.write_text(str(count + 1))
    if count >= 1:
        raise SystemExit(9)
idx = args.index(command)
source, target = pathlib.Path(args[idx + 1]), pathlib.Path(args[idx + 2])
data = source.read_bytes()
if command == "encrypt":
    target.write_bytes(b"FAKE-CIPHERTEXT:" + data)
else:
    prefix = b"FAKE-CIPHERTEXT:"
    if not data.startswith(prefix):
        raise SystemExit(8)
    target.write_bytes(data[len(prefix):])
""")
        fake.chmod(0o755)
        self.old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = str(self.bin) + os.pathsep + self.old_path
        self.plain = self.root / "secrets.env"
        self.plain.write_text("# SANA_SECRETS_SCHEMA_VERSION=1\nDJANGO_SECRET_KEY=unit-test-secret\n")
        self.plain.chmod(0o600)
        os.chown(self.plain, 0, 0)
        self.workspace_root = Path("/run")
        self.patcher = patch.object(secrets, "private_workspace", self._workspace)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        os.environ["PATH"] = self.old_path
        os.environ.pop("SANA_FAKE_FAIL_DECRYPT_MARKER", None)
        self.temp.cleanup()

    def _workspace(self):
        path = Path(tempfile.mkdtemp(prefix="sana-secrets-test-", dir=self.workspace_root))
        os.chmod(path, 0o700)
        os.chown(path, 0, 0)
        return path

    def test_encrypt_creates_ciphertext_and_verifies_roundtrip(self):
        encrypted = self.root / "secrets.env.cred"
        secrets.encrypt_file(self.plain, encrypted, secrets.CREDENTIAL_NAME)
        self.assertTrue(encrypted.is_file())
        self.assertEqual(encrypted.stat().st_mode & 0o777, 0o600)
        self.assertNotEqual(encrypted.read_bytes(), self.plain.read_bytes())
        self.assertNotIn(b"unit-test-secret", encrypted.read_bytes())

    def test_legacy_migration_keeps_encrypted_recovery_and_removes_plaintext(self):
        encrypted = self.root / "secrets.env.cred"
        backup_dir = self.root / "backups"
        secrets.migrate_legacy(self.plain, encrypted, backup_dir, secrets.CREDENTIAL_NAME)
        self.assertFalse(self.plain.exists())
        self.assertTrue(encrypted.is_file())
        backups = list(backup_dir.glob("*.cred"))
        self.assertEqual(len(backups), 1)
        self.assertNotIn(b"unit-test-secret", encrypted.read_bytes())
        self.assertNotIn(b"unit-test-secret", backups[0].read_bytes())

    def test_decryption_failure_preserves_legacy_and_does_not_publish_final_file(self):
        encrypted = self.root / "secrets.env.cred"
        backup_dir = self.root / "backups"
        marker = self.root / "decrypt-count"\n        os.environ["SANA_FAKE_FAIL_DECRYPT_MARKER"] = str(marker)
        with self.assertRaises(secrets.SecretError):
            secrets.migrate_legacy(self.plain, encrypted, backup_dir, secrets.CREDENTIAL_NAME)
        self.assertTrue(self.plain.is_file())
        self.assertFalse(encrypted.exists())
        self.assertEqual(len(list(backup_dir.glob("*.cred"))), 1)

    def test_invalid_payload_is_rejected(self):
        self.plain.write_text("not-an-assignment\n")
        with self.assertRaises(secrets.SecretError):
            secrets.validate_payload(self.plain)


if __name__ == "__main__":
    if os.geteuid() != 0:
        raise SystemExit("run this test as root")
    unittest.main()
