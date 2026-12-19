# P1 regressions: unsupported intents must not be promoted by the LLM.

import pytest

from src.agent.graph import TicketAgent


async def classify_with_model(question, model_intents):
    agent = TicketAgent(None, None, mode="D", provider="offline")
    # Stub the provider and model response; no external API request is made.
    agent.llm.provider = "openai"

    async def understand(_):
        return {
            "intents": model_intents,
            "topics": ["warranty"] if "warranty" in model_intents else [],
            "confidence": 0.99,
        }, {}

    agent.llm.understand = understand
    ticket = {
        "text": question,
        "product_id": "PRD-08",
        "serial": "SN-0008",
        "customer_id": "CUS-008",
        "part_id": "PART-08",
    }
    return await agent.classify({"ticket": ticket})


@pytest.mark.asyncio
@pytest.mark.parametrize("question", [
    "仓库还有三件，明天可以寄出吗？",
    "能否发运取决于在库量吗？",
    "可用量不为零也不能发货吗？",
])
async def test_stock_dispatch_requires_parts_topic(question):
    result = await classify_with_model(question, ["parts"])
    assert result["category"] == "parts"
    assert result["plan"]["topics"] == ["parts"]
    assert "part_id" in result["plan"]["required_fields"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("question", "prediction"), [
    ("仓库支持消防认证吗？", ["parts"]),
    ("库房数量需要报备吗？", ["parts"]),
    ("今天能寄出吗？", ["parts"]),
    ("仓库余量已登记。合同能寄出吗？", ["parts"]),
    ("这台设备还在保修期吗？", ["parts"]),
    ("这台设备还有保修吗？", ["warranty", "parts"]),
    ("我不查库存，只想了解认证。", ["unknown"]),
])
async def test_unconfirmed_or_conflicting_scope_cannot_enable_tools(question, prediction):
    result = await classify_with_model(question, prediction)
    assert result["category"] == "unknown"
    assert result["plan"]["intents"] == []
    assert result["plan"]["topics"] == []
    assert not result["plan"]["tools_eligible"]


@pytest.mark.asyncio
async def test_unsupported_certification_question_stays_unknown():
    result = await classify_with_model("支持零重力运行认证吗", ["warranty"])

    assert result["category"] == "unknown"
    assert result["plan"]["intents"] == []
    assert result["plan"]["topics"] == []
    assert "intent_scope_unconfirmed" in result["reasons"]


@pytest.mark.asyncio
async def test_rule_recognized_warranty_question_can_use_model_refinement():
    result = await classify_with_model("这台设备的保修还有多久", ["warranty"])

    assert result["category"] == "warranty"
    assert "warranty" in result["plan"]["intents"]


@pytest.mark.asyncio
async def test_model_can_still_promote_unknown_question_to_safety():
    result = await classify_with_model("设备出现了危险情况", ["safety"])

    assert result["category"] == "safety"
    assert result["priority"] == "P0"
    assert result["plan"]["intents"] == []
