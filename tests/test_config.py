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
        self.assertEqual(registry.public_names, ["byteplus"])

    def test_multiple_named_byteplus_accounts(self):
        environment = {
            "BYTEPLUS_PROVIDER_NAME": "video-a",
            "BYTEPLUS_BASE_URL": "https://a.example/api/v3",
            "BYTEPLUS_API_KEY": "key-a",
            "BYTEPLUS_PROVIDER_INSTANCES": "video-b=BYTEPLUS_VIDEO_B",
            "BYTEPLUS_VIDEO_B_BASE_URL": "https://b.example/api/v3/",
            "BYTEPLUS_VIDEO_B_API_KEY": "key-b",
            "DEFAULT_AGENT_PROVIDER": "video-a",
        }
        with patch.dict(os.environ, environment, clear=True):
            settings = Settings.from_env()
        registry = load_provider_registry(settings)

        self.assertEqual(settings.byteplus_provider_instances, (("video-b", "https://b.example/api/v3", "key-b"),))
        self.assertEqual(registry.public_names, ["video-a", "video-b"])
        self.assertEqual(registry.get("video-a").base_url, "https://a.example/api/v3")
        self.assertEqual(registry.get("video-b").base_url, "https://b.example/api/v3")
        self.assertIs(registry.get("video-a"), registry.get("byteplus"))


if __name__ == "__main__":
    unittest.main()
