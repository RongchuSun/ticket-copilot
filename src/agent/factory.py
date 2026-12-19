"""Keep API and evaluation selection identical without changing the ablation modes."""
import os

from src.agent.graph import TicketAgent
from src.agent.verified_reply import VerifiedReplyAgent


def create_agent(retriever, gateway, *, mode='D', provider=None):
    enabled = mode == 'D' and os.getenv('COPILOT_VERIFIED_REPLY', '0') == '1'
    agent_cls = VerifiedReplyAgent if enabled else TicketAgent
    return agent_cls(retriever, gateway, mode=mode, provider=provider)
