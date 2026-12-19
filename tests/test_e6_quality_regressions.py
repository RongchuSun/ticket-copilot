# E6_PATCH_V2 regression tests for evidence fallback and mandatory limits.
import pytest

from src.agent.graph import TicketAgent
from src.llm.client import GroundingRejectedError


class SyntheticTools:
    async def verify_identity(self, product_id, serial, customer_id):
        # This test double represents the consistent synthetic PRD-08 identity.
        # Any conflicting tuple fails closed, matching the production preflight contract.
        return {
            'matched': (product_id, serial, customer_id)
            == ('PRD-08', 'SN-0008', 'CUS-008')
        }

    async def read(self, name, arguments):
        if name == "get_warranty":
            return {
                "found": True,
                "serial": "SN-0008",
                "customer_id": "CUS-008",
                "product_id": "PRD-08",
                "part_id": "PART-08",
                "active": True,
                "expires_on": "2027-12-31",
                "as_of": "2026-12-16",
            }
        if name == "get_ticket_history":
            return {"found": True, "customer_id": "CUS-008", "tickets": []}
        if name == "check_stock":
            return {
                "found": True,
                "part_id": "PART-08",
                "quantity": 16,
                "checked_at": "2026-12-16T00:00:00+00:00",
            }
        raise AssertionError(f"Unexpected tool: {name}")


def install_retrieval_stub(agent, row, captured=None):
    async def fake_retrieve(query, product_id, intents, topics, mode, llm):
        if captured is not None:
            captured["intents"] = list(intents)
            captured["topics"] = list(topics)
        return [{**row, "score": 0.9, "confidence": 0.9}], {"second_retrieval": False}

    agent.retriever.retrieve = fake_retrieve


async def test_empty_model_topics_recover_and_grounding_rejection_keeps_verified_facts(retrieval):
    agent = TicketAgent(retrieval, SyntheticTools(), mode="D", provider="openai")
    captured = {}
    install_retrieval_stub(agent, retrieval.by_id["PRD-08#parts"], captured)

    async def understand(_):
        # Reproduces CHALLENGE-010: intent is correct but model topics are empty.
        return {"intents": ["parts"], "topics": [], "confidence": 0.95}, {}

    async def reject_grounding(*_):
        raise GroundingRejectedError("Grounding check rejected generated clauses")

    agent.llm.understand = understand
    agent.llm.generate = reject_grounding

    result = await agent.run({
        "text": "库房数量大于零就能今天发走吗？",
        "product_id": "PRD-08",
        "serial": "SN-0008",
        "customer_id": "CUS-008",
        "part_id": "PART-08",
    })

    assert "parts" in captured["topics"]
    assert result["route"] == "human_review"
    assert result["refused"] is False
    assert "grounding_rejected" in result["reasons"]
    assert "[PRD-08#parts]" in result["draft"]
    assert "[policy#insufficient]" not in result["draft"]
    assert "备件 PART-08 当前库存：16 件" in result["draft"]
    assert "库存不代表预留或发货承诺" in result["draft"]


@pytest.mark.parametrize(
    ("section", "question", "incomplete_clause"),
    [
        ("start", "设备不启动", "检查外部电源连接和面板开关。"),
        ("drain", "设备不排水", "停止运行后检查外部排水管是否弯折。"),
    ],
)
async def test_missing_mandatory_limit_falls_back_to_verbatim_evidence(
    retrieval, section, question, incomplete_clause
):
    agent = TicketAgent(retrieval, object(), mode="C", provider="openai")
    row = retrieval.by_id[f"PRD-08#{section}"]
    install_retrieval_stub(agent, row)

    async def understand(_):
        return {"intents": ["fault"], "topics": [section], "confidence": 0.95}, {}

    async def incomplete_generation(*_):
        return [{"evidence_id": row["id"], "text": incomplete_clause}], {"status": "success"}

    agent.llm.understand = understand
    agent.llm.generate = incomplete_generation

    result = await agent.run({"text": question, "product_id": "PRD-08"})

    assert result["route"] == "human_review"
    assert result["refused"] is False
    assert "mandatory_limit_omitted" in result["reasons"]
    assert result["generated_clauses"] == []
    assert row["text"] in result["draft"]
    assert f"[{row['id']}]" in result["draft"]
