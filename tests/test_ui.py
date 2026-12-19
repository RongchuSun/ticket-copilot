import time
from pathlib import Path
from threading import Event

import httpx
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from src.api.main import app


APP_PATH = Path(__file__).resolve().parents[1] / 'src/ui/app.py'
HEADERS = {'X-Review-Key': 'test-review-key'}
PARTS = {'text': '需要一个备件，仓库还能发吗', 'product_id': 'PRD-08', 'serial': 'SN-0008',
         'customer_id': 'CUS-008', 'part_id': 'PART-08'}


def start_ui(monkeypatch, api, submission_gate=None):
    def request(method, url, **kwargs):
        kwargs.pop('timeout', None)
        if submission_gate is not None and method == 'POST' and url.endswith('/tickets'):
            assert submission_gate.wait(15), 'test submission gate timed out'
        return api.request(method, url, **kwargs)
    monkeypatch.setattr(httpx, 'request', request)
    ui = AppTest.from_file(str(APP_PATH), default_timeout=30)
    ui.run()
    assert not ui.exception
    return ui


def widget(elements, label):
    return next(element for element in elements if element.label == label)


def wait_for_generation(ui):
    deadline = time.monotonic() + 15
    while 'generation_future' in ui.session_state and time.monotonic() < deadline:
        time.sleep(.05)
        ui.run()
        assert not ui.exception
    assert 'generation_future' not in ui.session_state
    assert 'last_result' in ui.session_state
    return ui.session_state['last_result']


def test_streamlit_submission(monkeypatch):
    with TestClient(app) as api:
        ui = start_ui(monkeypatch, api)
        widget(ui.radio, '工作台导航').set_value('提交工单').run()
        widget(ui.button, '载入备件演示示例').click().run()
        assert widget(ui.text_input, '备件编号').value == 'PART-08'
        widget(ui.button, '生成带引用的草稿').click().run()
        assert not ui.exception
        result = wait_for_generation(ui)
        assert result['route'] == 'auto_draft'
        assert result['tool_calls'][0]['ok']
        assert not widget(ui.expander, '证据与工具查询').proto.expanded
        assert any('<span class="tc-citation">' in item.value for item in ui.markdown)
        assert any('trace_id' in item.value for item in ui.code)
        widget(ui.button, '在审核工作台查看此工单').click().run()
        assert not ui.exception
        assert ui.session_state['page'] == '审核工作台'
        assert ui.session_state['audit_selected'] == result['ticket_id']
        assert not widget(ui.expander, '证据与工具查询').proto.expanded
        # Merely opening the detail must not create any review feedback.
        before = api.get(f"/tickets/{result['ticket_id']}", headers=HEADERS).json()
        assert before['status'] == 'pending'
        assert not before['feedback']
        widget(ui.checkbox, '我已核查证据，确认执行本次审核操作').check()
        widget(ui.button, '提交人工审核').click().run()
        assert not ui.exception
        after = api.get(f"/tickets/{result['ticket_id']}", headers=HEADERS).json()
        assert after['status'] == 'approved'
        assert len(after['feedback']) == 1
        assert not any(b.label == '提交人工审核' for b in ui.button)
        widget(ui.selectbox, '审核状态').set_value('待审核').run()
        assert not ui.exception
        assert not any(s.label == '查看工单详情' for s in ui.selectbox)


def test_streamlit_safety_filter(monkeypatch):
    with TestClient(app) as api:
        ordinary = api.post('/tickets', json=PARTS, headers=HEADERS)
        safety = api.post('/tickets', json={**PARTS, 'text': '外壳漏电，摸着电麻'}, headers=HEADERS)
        assert ordinary.status_code == safety.status_code == 201
        ui = start_ui(monkeypatch, api)
        widget(ui.selectbox, '工单分类').set_value('安全风险').run()
        assert not ui.exception
        assert ui.session_state['audit_selected'] == safety.json()['ticket_id']
        assert list(widget(ui.selectbox, '操作').options) == ['批准升级']
        widget(ui.text_input, '搜索工单').set_value('不存在的工单').run()
        assert not ui.exception
        assert not any(b.label == '提交人工审核' for b in ui.button)
        widget(ui.button, '重置筛选').click().run()
        assert not ui.exception
        assert widget(ui.selectbox, '工单分类').value == '全部'
        assert len(widget(ui.selectbox, '查看工单详情').options) == 2


def test_streamlit_supplement_refreshes_revision(monkeypatch):
    with TestClient(app) as api:
        ticket = api.post('/tickets', json={k: v for k, v in PARTS.items() if k != 'part_id'}, headers=HEADERS)
        assert ticket.status_code == 201
        ticket_id = ticket.json()['ticket_id']
        ui = start_ui(monkeypatch, api)
        widget(ui.text_input, '备件编号').set_value('PART-08')
        widget(ui.button, '补充并重新核验').click().run()
        assert not ui.exception
        current = api.get(f'/tickets/{ticket_id}', headers=HEADERS).json()
        assert current['revision'] == 2
        assert current['payload']['part_id'] == 'PART-08'
        assert len(current['revisions']) == 2
        assert current['status'] == 'pending'
        assert not current['feedback']


def test_streamlit_generation_survives_navigation(monkeypatch):
    gate = Event()
    with TestClient(app) as api:
        ui = start_ui(monkeypatch, api, submission_gate=gate)
        try:
            widget(ui.radio, '工作台导航').set_value('提交工单').run()
            widget(ui.button, '载入备件演示示例').click().run()
            widget(ui.button, '生成带引用的草稿').click().run()
            assert not ui.exception
            assert 'generation_future' in ui.session_state
            assert widget(ui.button, '生成带引用的草稿').disabled
            widget(ui.radio, '工作台导航').set_value('PoC 统计').run()
            assert not ui.exception
            assert any('正在生成工单' in element.value for element in ui.info)
            widget(ui.radio, '工作台导航').set_value('提交工单').run()
            assert not ui.exception
            assert widget(ui.button, '生成带引用的草稿').disabled
            assert widget(ui.text_input, '备件编号').value == 'PART-08'
            gate.set()
            result = wait_for_generation(ui)
            tickets = api.get('/tickets', headers=HEADERS).json()
            assert len(tickets) == 1
            assert tickets[0]['id'] == result['ticket_id']
            assert any('<span class="tc-citation">' in item.value for item in ui.markdown)
            widget(ui.radio, '工作台导航').set_value('审核工作台').run()
            assert not ui.exception
            widget(ui.radio, '工作台导航').set_value('提交工单').run()
            assert not ui.exception
            assert ui.session_state['last_result']['ticket_id'] == result['ticket_id']
        finally:
            gate.set()


def test_streamlit_cycles_demo_examples(monkeypatch):
    with TestClient(app) as api:
        ui = start_ui(monkeypatch, api)
        widget(ui.radio, '工作台导航').set_value('提交工单').run()
        cases = [('PRD-08', 'PART-08'), ('PRD-03', 'PART-03'), ('PRD-05', 'PART-05'),
                 ('PRD-07', ''), ('PRD-04', 'PART-08'), ('PRD-02', 'PART-02'), ('PRD-08', 'PART-08')]
        for product, part in cases:
            widget(ui.button, '载入备件演示示例').click().run()
            assert not ui.exception
            assert widget(ui.text_input, '产品型号').value == product
            assert widget(ui.text_input, '备件编号').value == part
        assert not api.get('/tickets', headers=HEADERS).json()


def test_streamlit_demo_switch_clears_preview(monkeypatch):
    with TestClient(app) as api:
        ui = start_ui(monkeypatch, api)
        widget(ui.radio, '工作台导航').set_value('提交工单').run()
        widget(ui.button, '载入备件演示示例').click().run()
        widget(ui.button, '生成带引用的草稿').click().run()
        first = wait_for_generation(ui)
        assert any(b.label == '在审核工作台查看此工单' for b in ui.button)
        widget(ui.button, '载入备件演示示例').click().run()
        assert not ui.exception
        assert widget(ui.text_input, '产品型号').value == 'PRD-03'
        assert 'last_result' not in ui.session_state
        assert not any(b.label == '在审核工作台查看此工单' for b in ui.button)
        assert not any('工单已保存' in item.value for item in ui.success)
        assert not any(e.label == '证据与工具查询' for e in ui.expander)
        tickets = api.get('/tickets', headers=HEADERS).json()
        assert len(tickets) == 1
        assert tickets[0]['id'] == first['ticket_id']
        widget(ui.button, '生成带引用的草稿').click().run()
        second = wait_for_generation(ui)
        assert second['ticket_id'] != first['ticket_id']
        tickets = api.get('/tickets', headers=HEADERS).json()
        assert {ticket['id'] for ticket in tickets} == {first['ticket_id'], second['ticket_id']}
