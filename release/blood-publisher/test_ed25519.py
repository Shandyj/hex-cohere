"""Offline OpenSSL 3 interoperability check using only RFC 8032 §7.1 test 2 public data."""
import subprocess
import unittest

from channel import verify_signature


class Ed25519(unittest.TestCase):
    def test_rfc8032(self):
        public = "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c"
        signature = bytes.fromhex("92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
                                  "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00")
        verify_signature(public, b"r", signature)
        with self.assertRaises(subprocess.CalledProcessError):
            verify_signature(public, b"r\n", signature)
        with self.assertRaises(subprocess.CalledProcessError):
            verify_signature(public, b"r", signature[:-1] + b"\x01")


if __name__ == "__main__":
    unittest.main()
