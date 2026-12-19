from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class TicketInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    text: str = Field(min_length=1, max_length=8000)
    product_id: str | None = Field(default=None, pattern=r'^PRD-\d{2}$')
    serial: str | None = Field(default=None, pattern=r'^SN-\d{4}$')
    customer_id: str | None = Field(default=None, pattern=r'^CUS-\d{3}$')
    part_id: str | None = Field(default=None, pattern=r'^PART-\d{2}$')


class ReviewInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['approve', 'edit', 'escalate', 'reject']
    reviewer: str = Field(min_length=1, max_length=100)
    confirmed: bool = False
    reason: str = Field(default='', max_length=2000)
    expected_revision: int = Field(default=1, ge=1)
    reason_code: Literal['none', 'wrong_section', 'unclear_policy', 'missing_info', 'business_data', 'wording', 'other'] = 'none'
    edited_draft: str | None = Field(default=None, max_length=8000)


class SupplementFields(TicketInput):
    text: str | None = Field(default=None, min_length=1, max_length=2000)


class SupplementInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: int = Field(ge=1)
    request_id: str = Field(min_length=8, max_length=100, pattern=r'^[a-zA-Z0-9_-]+$')
    fields: SupplementFields
    reviewer: str = Field(min_length=1, max_length=100)


class IntentOutput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    intents: list[Literal['warranty', 'parts', 'fault', 'unknown', 'safety']] = Field(min_length=1, max_length=5)
    topics: list[Literal['warranty', 'parts', 'start', 'noise', 'drain']] = Field(max_length=5)
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False, strict=True)


class RewriteOutput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    queries: list[str] = Field(min_length=1, max_length=3)


class DraftClause(BaseModel):
    model_config = ConfigDict(extra='forbid')
    evidence_id: str = Field(max_length=100)
    text: str = Field(min_length=1, max_length=600)


class DraftOutput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    clauses: list[DraftClause] = Field(min_length=1, max_length=8)
