"""Tests for the db fingerprint check used by enroll_secure_boot_db() in default_platform.conf."""
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path


CONF_PATH = Path(__file__).parents[1] / "default_platform.conf"
FUNCTIONS = ("efi_sig_list_cert_fingerprints", "db_certs_already_enrolled")
TOOLS = ("openssl", "cert-to-efi-sig-list", "sign-efi-sig-list", "sig-list-to-certs")
SHELLS = [shell for shell in ("sh", "bash") if shutil.which(shell)]
VARIABLE_ATTRIBUTES = struct.pack("<I", 0x27)


def extract_functions():
    text = CONF_PATH.read_text()
    bodies = []
    for name in FUNCTIONS:
        match = re.search(r"^{}\(\)\n\{{\n.*?^\}}\n".format(name), text, re.M | re.S)
        assert match, "{} not found in {}".format(name, CONF_PATH)
        bodies.append(match.group(0))
    return "\n".join(bodies)


@unittest.skipUnless(all(shutil.which(tool) for tool in TOOLS), "efitools/openssl not available")
class DbCertsAlreadyEnrolledTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.functions = extract_functions()
        self._run("openssl", "req", "-new", "-x509", "-newkey", "rsa:2048", "-noenc",
                  "-subj", "/CN=test KEK/", "-days", "1",
                  "-keyout", "KEK.key", "-out", "KEK.crt")

    def _run(self, *args):
        subprocess.run(args, cwd=self.tmp, check=True, capture_output=True)

    def _cert(self, name):
        self._run("openssl", "req", "-new", "-x509", "-newkey", "rsa:2048", "-noenc",
                  "-subj", "/CN={}/".format(name), "-days", "1",
                  "-keyout", name + ".key", "-out", name + ".crt")
        return name + ".crt"

    def _esl(self, cert, owner):
        esl = "{}-{}.esl".format(cert, owner[:8])
        self._run("cert-to-efi-sig-list", "-g", owner, cert, esl)
        return (self.tmp / esl).read_bytes()

    def _auth(self, *certs):
        esl = b"".join(self._esl(cert, "00000000-0000-0000-0000-000000000000") for cert in certs)
        (self.tmp / "DB.esl").write_bytes(esl)
        self._run("sign-efi-sig-list", "-a", "-c", "KEK.crt", "-k", "KEK.key",
                  "db", "DB.esl", "DB.auth")
        return self.tmp / "DB.auth"

    def _efivar(self, *certs, owner="d719b2cb-3d3a-4596-a3bc-dad00e67656f"):
        path = self.tmp / "db-efivar"
        path.write_bytes(VARIABLE_ATTRIBUTES + b"".join(self._esl(cert, owner) for cert in certs))
        return path

    def _enrolled(self, auth, efivar):
        results = set()
        for shell in SHELLS:
            script = '{}\ndb_certs_already_enrolled "$1" "$2"'.format(self.functions)
            result = subprocess.run([shell, "-c", script, shell, str(auth), str(efivar)],
                                    capture_output=True)
            results.add(result.returncode == 0)
        self.assertEqual(len(results), 1, "sh and bash disagree")
        return results.pop()

    def test_cert_enrolled_with_different_owner_guid_is_detected(self):
        """Skip enrollment when db already holds the cert under another owner GUID."""
        db = self._cert("db")
        self.assertTrue(self._enrolled(self._auth(db), self._efivar(self._cert("other"), db)))

    def test_cert_missing_from_db_is_not_enrolled(self):
        """Enroll when the image's cert is absent from db."""
        self.assertFalse(self._enrolled(self._auth(self._cert("db")), self._efivar(self._cert("other"))))

    def test_partially_enrolled_update_is_not_enrolled(self):
        """Enroll when only some of the update's certs are already in db."""
        db, db2 = self._cert("db"), self._cert("db2")
        self.assertFalse(self._enrolled(self._auth(db, db2), self._efivar(db)))

    def test_empty_db_variable_is_not_enrolled(self):
        """Enroll into an empty db."""
        efivar = self.tmp / "db-efivar"
        efivar.write_bytes(VARIABLE_ATTRIBUTES)
        self.assertFalse(self._enrolled(self._auth(self._cert("db")), efivar))

    def test_missing_db_variable_or_malformed_auth_falls_back_to_enrolling(self):
        """Treat unreadable or malformed input as not enrolled."""
        db = self._cert("db")
        efivar = self._efivar(db)
        self.assertFalse(self._enrolled(self._auth(db), self.tmp / "missing"))
        malformed = self.tmp / "malformed.auth"
        malformed.write_bytes(b"\xff" * 64)
        self.assertFalse(self._enrolled(malformed, efivar))


if __name__ == "__main__":
    unittest.main()
