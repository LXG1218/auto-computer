from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "skill" / "auto-computer" / "scripts"))

import files_fast


class FilesFinalTests(unittest.TestCase):
    def test_contains_finds_text_past_former_two_megabyte_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "late.txt"
            target.write_bytes((b"ordinary content\n" * 160_000) + "目标短语在文件末尾".encode("utf-8"))
            self.assertGreater(target.stat().st_size, 2_000_000)
            self.assertTrue(files_fast._contains_text(target, "目标短语在文件末尾"))
            self.assertEqual([], files_fast.find_files(str(root), contains="certainly absent"))
            self.assertEqual([str(target)], [item["path"] for item in files_fast.find_files(str(root), contains="目标短语在文件末尾")])

    def test_matches_across_chunk_boundary_with_utf8_and_gbk(self):
        cases = (("utf-8", "跨块中文匹配"), ("gbk", "GBK编码匹配"))
        for encoding, needle in cases:
            with self.subTest(encoding=encoding), tempfile.TemporaryDirectory() as tmp:
                target = Path(tmp) / "boundary.txt"
                prefix = "x" * (files_fast._TEXT_CHUNK_BYTES - 2)
                target.write_bytes((prefix + needle + "z" * 2_100_000).encode(encoding))
                self.assertTrue(files_fast._contains_text(target, needle))

    def test_utf16_and_binary_keep_existing_decoding_behavior(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            unicode_file = root / "unicode.txt"
            unicode_file.write_bytes(("x" * 2_100_000 + "末尾字符").encode("utf-16"))
            binary_file = root / "binary.bin"
            binary_file.write_bytes(b"binary\x00\xff\x81\x82")
            self.assertTrue(files_fast._contains_text(unicode_file, "末尾字符"))
            decoded_prefix = files_fast._read_text_safe(binary_file)[:2]
            self.assertTrue(files_fast._contains_text(binary_file, decoded_prefix))

    def test_late_non_ascii_and_character_split_at_old_probe_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "late.txt"
            for encoding, offset in (("utf-8", 1_999_999), ("gbk", 2_100_000)):
                target.write_bytes(b"a" * offset + "跨界中文".encode(encoding))
                self.assertTrue(files_fast._contains_text(target, "跨界中文"))

    def test_explicit_prefix_reader_retains_its_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "prefix.txt"
            target.write_text("prefix " + "x" * 1000 + " end", encoding="utf-8")
            self.assertEqual("prefix ", files_fast._read_text_safe(target, max_bytes=7))


if __name__ == "__main__":
    unittest.main()
