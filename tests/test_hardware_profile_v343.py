import unittest
from unittest.mock import patch
from fastapi import HTTPException

from backend.hardware_profile import (
    TIER_DEFINITIONS,
    get_active_hardware_profile,
    recommend_tier,
)
from backend.main import (
    HardwareProfilePayload,
    get_hardware_profile_endpoint,
    get_workflow_guideline,
    health_check,
    update_hardware_profile_endpoint,
)


class TestHardwareProfileV343(unittest.TestCase):
    def test_recommend_tier_across_all_five_hardware_segments(self):
        # Low: <= GTX 1660S (i3-12100F + 1650, i5-12400F + 1660S)
        self.assertEqual(
            recommend_tier({"cpu_threads": 8, "ram_gb": 16, "gpu_name": "NVIDIA GeForce GTX 1650", "vram_gb": 4.0, "gpu_vendor": "nvidia"}),
            "low",
        )
        self.assertEqual(
            recommend_tier({"cpu_threads": 12, "ram_gb": 16, "gpu_name": "NVIDIA GeForce GTX 1660 SUPER", "vram_gb": 6.0, "gpu_vendor": "nvidia"}),
            "low",
        )
        # Mid: RTX 2060S .. RTX 4060
        self.assertEqual(
            recommend_tier({"cpu_threads": 12, "ram_gb": 16, "gpu_name": "NVIDIA GeForce RTX 2060 SUPER", "vram_gb": 8.0, "gpu_vendor": "nvidia"}),
            "mid",
        )
        self.assertEqual(
            recommend_tier({"cpu_threads": 12, "ram_gb": 16, "gpu_name": "NVIDIA GeForce RTX 4060", "vram_gb": 8.0, "gpu_vendor": "nvidia"}),
            "mid",
        )
        # Mid-High: i5-14600KF + RTX 4070S
        self.assertEqual(
            recommend_tier({"cpu_threads": 20, "ram_gb": 32, "gpu_name": "NVIDIA GeForce RTX 4070 SUPER", "vram_gb": 12.0, "gpu_vendor": "nvidia"}),
            "mid_high",
        )
        # High: RTX 5070 Ti and above
        self.assertEqual(
            recommend_tier({"cpu_threads": 20, "ram_gb": 32, "gpu_name": "NVIDIA GeForce RTX 5070 Ti", "vram_gb": 16.0, "gpu_vendor": "nvidia"}),
            "high",
        )
        # Ultra: RTX 5090 flagship
        self.assertEqual(
            recommend_tier({"cpu_threads": 24, "ram_gb": 64, "gpu_name": "NVIDIA GeForce RTX 5090", "vram_gb": 32.0, "gpu_vendor": "nvidia"}),
            "ultra",
        )

    def test_override_higher_sets_warning_and_allows_execution(self):
        low_specs = {"cpu_threads": 8, "ram_gb": 16, "gpu_name": "NVIDIA GeForce GTX 1650", "vram_gb": 4.0, "gpu_vendor": "nvidia"}
        auto_prof = get_active_hardware_profile(selected_mode="auto", specs=low_specs)
        self.assertEqual(auto_prof["recommended_tier"], "low")
        self.assertEqual(auto_prof["effective_tier"], "low")
        self.assertFalse(auto_prof["is_override_higher"])
        self.assertEqual(auto_prof["warning_vi"], "")
        self.assertFalse(auto_prof["config"]["ocr_allow_gpu"])

        forced = get_active_hardware_profile(selected_mode="ultra", specs=low_specs)
        self.assertEqual(forced["effective_tier"], "ultra")
        self.assertTrue(forced["is_override_higher"])
        self.assertIn("tự chịu trách nhiệm", forced["warning_vi"])
        self.assertEqual(forced["config"]["render_workers"], TIER_DEFINITIONS["ultra"]["render_workers"])

    def test_low_tier_enables_ocr_gpu_only_when_vram_sufficient(self):
        gtx1660s = {"cpu_threads": 12, "ram_gb": 16, "gpu_name": "NVIDIA GeForce GTX 1660 SUPER", "vram_gb": 6.0, "gpu_vendor": "nvidia"}
        prof = get_active_hardware_profile(selected_mode="auto", specs=gtx1660s)
        self.assertEqual(prof["effective_tier"], "low")
        self.assertTrue(prof["config"]["ocr_allow_gpu"])
        self.assertEqual(prof["config"]["render_workers"], 1)
        self.assertEqual(prof["config"]["process_priority"], "below_normal")

    def test_hardware_profile_api_roundtrip(self):
        stored = {"hardware_profile": "auto"}
        with patch("backend.main.save_settings", side_effect=lambda u: (stored.update(u) or dict(stored))), \
             patch("backend.hardware_profile._read_saved_hardware_mode", side_effect=lambda: stored["hardware_profile"]):
            r0 = get_hardware_profile_endpoint()
            self.assertEqual(r0["selected_mode"], "auto")

            r1 = update_hardware_profile_endpoint(HardwareProfilePayload(mode="ultra"))
            self.assertEqual(r1["selected_mode"], "ultra")
            self.assertEqual(r1["effective_tier"], "ultra")

            with self.assertRaises(HTTPException) as ctx:
                update_hardware_profile_endpoint(HardwareProfilePayload(mode="invalid_tier"))
            self.assertEqual(ctx.exception.status_code, 400)

    def test_guideline_and_health_v343_endpoints(self):
        h = health_check()
        self.assertEqual(h["version"], "3.4.3")
        self.assertIn("hardware_profile", h)

        body = get_workflow_guideline()
        self.assertEqual(body["version"], "3.4.3")
        self.assertEqual(body["doc_path"], "docs/GUIDELINE_A_TO_Z.md")
        self.assertEqual(len(body["steps"]), 7)
        self.assertIn("KHÔNG tự viết script", body["rule_for_ai"])


if __name__ == "__main__":
    unittest.main()
