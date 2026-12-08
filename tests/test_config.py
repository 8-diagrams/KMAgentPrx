import os
import unittest
from unittest.mock import patch

from app.config import Settings
from app.providers.registry import load_provider_registry


class SettingsTest(unittest.TestCase):
    def test_byteplus_is_the_default(self):
        with patch.dict(os.environ, {}, clear=True):
            settings = Settings.from_env()

        self.assertEqual(settings.default_agent_provider, "byteplus")
        self.assertEqual(settings.volcengine_base_url, "https://ark.ap-southeast.bytepluses.com/api/v3")
        self.assertEqual(settings.log_dir, "./data/logs")
        self.assertEqual(settings.log_rotation, "100 MB")

    def test_byteplus_variables_take_precedence(self):
        environment = {
            "BYTEPLUS_BASE_URL": "https://byteplus.example/api/v3/",
            "BYTEPLUS_API_KEY": "byteplus-key",
            "VOLCENGINE_BASE_URL": "https://volcengine.example/api/v3",
            "VOLCENGINE_API_KEY": "volcengine-key",
        }
        with patch.dict(os.environ, environment, clear=True):
            settings = Settings.from_env()

        self.assertEqual(settings.volcengine_base_url, "https://byteplus.example/api/v3")
        self.assertEqual(settings.volcengine_api_key, "byteplus-key")

    def test_legacy_volcengine_variables_are_supported(self):
        environment = {
            "VOLCENGINE_BASE_URL": "https://ark.cn-beijing.volces.com/api/v3/",
            "VOLCENGINE_API_KEY": "legacy-key",
            "DEFAULT_AGENT_PROVIDER": "volcengine",
        }
        with patch.dict(os.environ, environment, clear=True):
            settings = Settings.from_env()

        self.assertEqual(settings.volcengine_base_url, "https://ark.cn-beijing.volces.com/api/v3")
        self.assertEqual(settings.volcengine_api_key, "legacy-key")
        self.assertEqual(settings.default_agent_provider, "volcengine")

    def test_registry_exposes_byteplus_and_legacy_alias(self):
        registry = load_provider_registry(Settings(volcengine_api_key="test-key"))

        self.assertEqual(registry.default_name, "byteplus")
        self.assertIs(registry.get("byteplus"), registry.get("volcengine"))


if __name__ == "__main__":
    unittest.main()
