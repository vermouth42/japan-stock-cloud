import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import env_config


class LoadLocalEnvTests(unittest.TestCase):
    # Ver.8.6: edinet_client.py/jquants_client.pyはimport時にenv_config.load_local_env()を
    # 呼び、実際のgrowth_edge/.env(本人のAPIキー)をos.environに読み込んでしまう。
    # 他のテストファイルが先にこれらをimportすると、EDINET_API_KEY/JQUANTS_API_KEYが
    # 既にos.environに存在し、setdefault()の仕様上、本テストの検証用の値に
    # 上書きされない(テスト分離が崩れる)。clear=Trueで完全に隔離する。
    def test_loads_keys_from_env_file_without_overwriting_existing(self):
        with tempfile.TemporaryDirectory() as d:
            env_path = Path(d) / ".env"
            env_path.write_text('EDINET_API_KEY=from_file\nALREADY_SET=should_not_overwrite\n',
                                 encoding="utf-8")
            with mock.patch.dict(os.environ, {"ALREADY_SET": "from_environment"}, clear=True):
                env_config._loaded = False  # テストごとにリセット
                env_config.load_local_env(env_path)
                self.assertEqual(os.environ.get("EDINET_API_KEY"), "from_file")
                self.assertEqual(os.environ.get("ALREADY_SET"), "from_environment")

    def test_missing_file_is_a_silent_noop(self):
        env_config._loaded = False
        env_config.load_local_env(Path("does_not_exist.env"))  # 例外を投げない

    def test_bom_prefixed_file_does_not_corrupt_first_key_name(self):
        # Ver.8.6: PowerShellのSet-Content既定(UTF-8 with BOM)で書かれた.envだと、
        # 先頭行のキー名に﻿が混入し最初の変数が読めなくなる事故があった
        # (実際の.envで発見、EDINET_API_KEYが読み込めていなかった)。再発防止。
        with tempfile.TemporaryDirectory() as d:
            env_path = Path(d) / ".env"
            env_path.write_bytes(
                b"\xef\xbb\xbfEDINET_API_KEY=first_line_value\nJQUANTS_API_KEY=second_line_value\n")
            with mock.patch.dict(os.environ, {}, clear=True):
                env_config._loaded = False
                env_config.load_local_env(env_path)
                self.assertEqual(os.environ.get("EDINET_API_KEY"), "first_line_value")
                self.assertEqual(os.environ.get("JQUANTS_API_KEY"), "second_line_value")


if __name__ == "__main__":
    unittest.main()
