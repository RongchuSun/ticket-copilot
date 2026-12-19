import json
import shutil
from argparse import Namespace

import pytest

from eval import compare, runner
from src.agent.factory import create_agent
from src.agent.graph import TicketAgent
from src.agent.verified_reply import VerifiedReplyAgent


@pytest.mark.parametrize('flag', [None, '0', '1'])
def test_agent_selection(monkeypatch, flag):
    if flag is None:
        monkeypatch.delenv('COPILOT_VERIFIED_REPLY', raising=False)
    else:
        monkeypatch.setenv('COPILOT_VERIFIED_REPLY', flag)
    for mode in 'ABCD':
        agent = create_agent(None, None, mode=mode, provider='offline')
        expected = VerifiedReplyAgent if flag == '1' and mode == 'D' else TicketAgent
        assert type(agent) is expected
        assert agent.mode == mode and agent.llm.provider == 'offline'


async def test_runner_reports_actual_agent(tmp_path, monkeypatch, capsys):
    # Keep temporary reports and human-review scaffolding outside the project.
    (tmp_path / 'eval').mkdir()
    for name in ('config.yaml', 'eval/golden.json'):
        shutil.copyfile(runner.ROOT / name, tmp_path / name)
    monkeypatch.setattr(runner, 'ROOT', tmp_path)
    paths = []
    for flag, cls in [('0', 'TicketAgent'), ('1', 'VerifiedReplyAgent')]:
        monkeypatch.setenv('COPILOT_VERIFIED_REPLY', flag)
        path = tmp_path / f'run_{flag}.json'
        paths.append(str(path))
        await runner.main(Namespace(provider='offline', output=str(path), modes=['A', 'D'],
                                    limit=10, judge=None, retrieval_only=False, concurrency=1))
        runs = json.loads(path.read_text())['experiments']
        assert runs['A']['agent_class'] == 'TicketAgent'
        assert runs['D']['agent_class'] == cls
        assert (runs['D']['template_count'] > 0) == (flag == '1')
        assert runs['D']['metrics']['model_calls'] == 0
        partial = json.loads((tmp_path / f'run_{flag}_partial.json').read_text())
        assert (partial['mode'], partial['agent_class']) == ('D', cls)
        assert f'| D | {cls} |' in path.with_suffix('.md').read_text()
    capsys.readouterr()
    compare.main(paths)
    table = capsys.readouterr().out
    assert 'offline / VerifiedReplyAgent | D' in table
    assert 'offline / TicketAgent | D' in table
    legacy = json.loads((tmp_path / 'run_0.json').read_text())
    legacy['experiments']['D'].pop('agent_class')
    old = tmp_path / 'legacy.json'
    old.write_text(json.dumps(legacy))
    compare.main([str(old), paths[1]])
    assert 'offline / unrecorded | D' in capsys.readouterr().out
