import base64
import hashlib
import unittest

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from trial_import import Trial, TrialError, package_container, upload_encrypted


class Blob:
    def upload_blob(self, ciphertext, *, metadata, overwrite):
        self.payload = b"".join(ciphertext)
        self.iv = base64.b64decode(metadata["IV"], validate=True)
        self.overwrite = overwrite

    def set_http_headers(self, settings):
        self.md5 = settings.content_md5

    def create_snapshot(self):
        self.snapshot_size = len(self.payload)


class Container:
    def get_blob_client(self, name):
        self.blob = Blob()
        return self.blob


class PackageEncryptionTests(unittest.TestCase):
    def test_changed_job_identity_stops_before_a_runtime_request(self):
        import os
        from unittest.mock import Mock, patch
        from uuid import uuid4
        credential=Mock()
        state={"job":str(uuid4()),"site":"https://target.sharepoint.com/sites/trial","sourceclient":str(uuid4())}
        trial=Trial(state,Mock(),credential)
        with patch.dict(os.environ,SOURCE_CLIENT_ID=str(uuid4())),self.assertRaises(TrialError) as error:
            trial.request("graph-site","https://graph.microsoft.com/v1.0/sites/target")
        self.assertEqual(error.exception.code,"JobIdentityConfigurationChanged")
        credential.get_token.assert_not_called()

    def test_roundtrip_and_snapshot_for_each_file(self):
        key = bytes(range(32))
        for parts in ([b""], [b"1234", b"567890abcdef", b"abcdefg"]):
            container = Container()
            digest = hashlib.sha256()
            upload_encrypted(container, "r0.dat", parts, key, digest)
            blob = container.blob
            decryptor = Cipher(algorithms.AES(key), modes.CBC(blob.iv)).decryptor()
            padded = decryptor.update(blob.payload) + decryptor.finalize()
            unpadder = padding.PKCS7(128).unpadder()
            self.assertEqual(unpadder.update(padded) + unpadder.finalize(), b"".join(parts))
            self.assertEqual(digest.digest(), hashlib.sha256(b"".join(parts)).digest())
            self.assertEqual(blob.snapshot_size, len(blob.payload))
            self.assertEqual(blob.md5, hashlib.md5(blob.payload, usedforsecurity=False).digest())
            self.assertFalse(blob.overwrite)

    def test_container_requires_trusted_https_storage_origin(self):
        with self.assertRaises(TrialError):
            package_container("https://example.com/manifest")
