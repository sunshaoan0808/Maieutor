"""阶段 4（solder-case）五要素清单纯函数测试。"""
import unittest
from app.services.pilot_case_service import (
    PILOT_CASE_STAGE,
    CASE_ELEMENT_KEYS,
    CASE_LABELS,
    case_labels,
    normalize_pilot_case_elements,
    pilot_case_block,
)

class PilotCasePureTests(unittest.TestCase):
    def test_stage_constant(self):
        self.assertEqual(PILOT_CASE_STAGE, "solder-case")

    def test_element_keys_order(self):
        self.assertEqual(list(CASE_ELEMENT_KEYS), [
            "conditions", "basis", "inputs", "validation", "risks"
        ])

    def test_labels_zh(self):
        labels = case_labels("zh-CN")
        self.assertEqual(labels["conditions"], "真实工况")
        self.assertEqual(labels["basis"], "选型依据")
        self.assertEqual(labels["inputs"], "量化输入")
        self.assertEqual(labels["validation"], "验证对照")
        self.assertEqual(labels["risks"], "失效风险与缓解")

    def test_labels_en(self):
        labels = case_labels("en-US")
        self.assertEqual(labels["conditions"], "Real Operating Conditions")
        self.assertEqual(labels["basis"], "Selection Basis")
        self.assertEqual(labels["inputs"], "Quantified Inputs")
        self.assertEqual(labels["validation"], "Validation Comparison")
        self.assertEqual(labels["risks"], "Failure Risks & Mitigations")

    def test_valid_items_return_canonical_order(self):
        items = [
            {"key": "risks", "answer": "主要失效模式为焊点疲劳开裂，缓解措施为优化焊点几何"},
            {"key": "conditions", "answer": "载荷类型：温度循环；温度范围 -40°C~125°C；材料 SnAgCu，焊点高度 120μm"},
            {"key": "validation", "answer": "热循环试验 1000 次后开裂率 <5%，仿真寿命与试验偏差 <15%"},
            {"key": "inputs", "answer": "ΔT=125°C, f=0.1Hz, 层间金属化合物厚度 3μm, 焊点高度 120μm"},
            {"key": "basis", "answer": "选择 Coffin-Manson 模型，适用于温度循环疲劳、应力幅低于屈服强度"},
        ]
        result = normalize_pilot_case_elements(items, "zh-CN")
        self.assertIsNotNone(result)
        self.assertEqual([item["key"] for item in result], list(CASE_ELEMENT_KEYS))
        # Labels must come from server-side locale, not client
        self.assertEqual(result[0]["label"], "真实工况")
        self.assertEqual(result[1]["label"], "选型依据")
        self.assertEqual(result[2]["label"], "量化输入")
        self.assertEqual(result[3]["label"], "验证对照")
        self.assertEqual(result[4]["label"], "失效风险与缓解")

    def test_missing_element_raises(self):
        items = [
            {"key": "conditions", "answer": "载荷类型：温度循环；温度范围 -40°C~125°C"},
            {"key": "basis", "answer": "选择 Coffin-Manson 模型"},
            {"key": "inputs", "answer": "ΔT=125°C"},
            {"key": "validation", "answer": "热循环试验"},
            # missing risks
        ]
        with self.assertRaises(ValueError) as cm:
            normalize_pilot_case_elements(items, "zh-CN")
        self.assertIn("五要素必须包含", str(cm.exception))

    def test_duplicate_key_raises(self):
        items = [
            {"key": "conditions", "answer": "载荷类型：温度循环"},
            {"key": "basis", "answer": "选择 Coffin-Manson 模型"},
            {"key": "inputs", "answer": "ΔT=125°C"},
            {"key": "validation", "answer": "热循环试验"},
            {"key": "conditions", "answer": "重复的工况"},  # duplicate
        ]
        with self.assertRaises(ValueError) as cm:
            normalize_pilot_case_elements(items, "zh-CN")
        self.assertIn("五要素必须包含", str(cm.exception))

    def test_short_answer_raises(self):
        items = [
            {"key": "conditions", "answer": "载荷类型：温度循环"},
            {"key": "basis", "answer": "选择 Coffin-Manson 模型"},
            {"key": "inputs", "answer": "ΔT=125°C"},
            {"key": "validation", "answer": "热循环试验"},
            {"key": "risks", "answer": "x"},  # too short
        ]
        with self.assertRaises(ValueError) as cm:
            normalize_pilot_case_elements(items, "zh-CN")
        self.assertIn("五要素作答过短", str(cm.exception))

    def test_long_answer_raises(self):
        long = "x" * 2001
        items = [
            {"key": "conditions", "answer": "载荷类型：温度循环"},
            {"key": "basis", "answer": "选择 Coffin-Manson 模型"},
            {"key": "inputs", "answer": "ΔT=125°C"},
            {"key": "validation", "answer": "热循环试验"},
            {"key": "risks", "answer": long},
        ]
        with self.assertRaises(ValueError) as cm:
            normalize_pilot_case_elements(items, "zh-CN")
        self.assertIn("五要素作答过短", str(cm.exception))  # validation is same for too long

    def test_wrong_key_raises(self):
        items = [
            {"key": "conditions", "answer": "载荷类型：温度循环"},
            {"key": "basis", "answer": "选择 Coffin-Manson 模型"},
            {"key": "inputs", "answer": "ΔT=125°C"},
            {"key": "validation", "answer": "热循环试验"},
            {"key": "unknown", "answer": "未知要素"},  # wrong key
        ]
        with self.assertRaises(ValueError) as cm:
            normalize_pilot_case_elements(items, "zh-CN")
        self.assertIn("五要素必须包含", str(cm.exception))

    def test_none_input_returns_none(self):
        result = normalize_pilot_case_elements(None, "zh-CN")
        self.assertIsNone(result)

    def test_block_format_zh(self):
        items = [
            {"key": "conditions", "label": "真实工况", "answer": "载荷类型：温度循环；温度范围 -40°C~125°C"},
            {"key": "basis", "label": "选型依据", "answer": "选择 Coffin-Manson 模型"},
            {"key": "inputs", "label": "量化输入", "answer": "ΔT=125°C"},
            {"key": "validation", "label": "验证对照", "answer": "热循环试验 1000 次"},
            {"key": "risks", "label": "失效风险与缓解", "answer": "焊点疲劳开裂"},
        ]
        block = pilot_case_block(items, "zh-CN")
        self.assertIn("【阶段 4 五要素清单】", block)
        self.assertIn("1. 真实工况：载荷类型：温度循环", block)
        self.assertIn("2. 选型依据：选择 Coffin-Manson 模型", block)
        self.assertIn("3. 量化输入：ΔT=125°C", block)
        self.assertIn("4. 验证对照：热循环试验 1000 次", block)
        self.assertIn("5. 失效风险与缓解：焊点疲劳开裂", block)

    def test_block_format_en(self):
        items = [
            {"key": "conditions", "label": "Real Operating Conditions", "answer": "Temp cycling -40°C to 125°C"},
            {"key": "basis", "label": "Selection Basis", "answer": "Coffin-Manson model"},
            {"key": "inputs", "label": "Quantified Inputs", "answer": "ΔT=125°C"},
            {"key": "validation", "label": "Validation Comparison", "answer": "1000 cycles test"},
            {"key": "risks", "label": "Failure Risks & Mitigations", "answer": "Solder fatigue"},
        ]
        block = pilot_case_block(items, "en-US")
        self.assertIn("【阶段 4 五要素清单】", block)
        self.assertIn("1. Real Operating Conditions", block)
        self.assertIn("2. Selection Basis", block)

    def test_empty_items_returns_empty_string(self):
        self.assertEqual(pilot_case_block([], "zh-CN"), "")

    def test_block_uses_server_labels_not_client(self):
        # Client might send wrong labels; server must use its own
        items = [
            {"key": "conditions", "label": "Wrong Label", "answer": "载荷类型：温度循环"},
            {"key": "basis", "label": "Wrong Label", "answer": "选择 Coffin-Manson 模型"},
            {"key": "inputs", "label": "Wrong Label", "answer": "ΔT=125°C"},
            {"key": "validation", "label": "Wrong Label", "answer": "热循环试验"},
            {"key": "risks", "label": "Wrong Label", "answer": "焊点疲劳开裂"},
        ]
        block = pilot_case_block(items, "zh-CN")
        self.assertIn("1. 真实工况：", block)
        self.assertNotIn("Wrong Label", block)

if __name__ == "__main__":
    unittest.main()
