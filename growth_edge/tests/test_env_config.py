import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import env_config


class LoadLocalEnvTests(unittest.TestCase):
    def test_loads_keys_from_env_file_without_overwriting_existing(self):
        with tempfile.TemporaryDirectory() as d:
            env_path = Path(d) / ".env"
            env_path.write_text('EDINET_API_KEY=from_file\nALREADY_SET=should_not_overwrite\n',
                                 encoding="utf-8")
            with mock.patch.dict(os.environ, {"ALREADY_SET": "from_environment"}, clear=False):
                env_config._loaded = False  # テストごとにリセット
                env_config.load_local_env(env_path)
                self.assertEqual(os.environ.get("EDINET_API_KEY"), "from_file")
                self.assertEqual(os.environ.get("ALREADY_SET"), "from_environment")
                del os.environ["EDINET_API_KEY"]

    def test_missing_file_is_a_silent_noop(self):
        env_config._loaded = False
        env_config.load_local_env(Path("does_not_exist.env"))  # 例外を投げない


if __name__ == "__main__":
    unittest.main()
