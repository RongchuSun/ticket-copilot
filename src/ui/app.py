# Ticket Copilot audit workbench v2.1
import html
import json
import os
import re
import time
import uuid
from concurrent.futures import Future
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from threading import Thread

import httpx
import streamlit as st
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / '.env')
API = os.getenv('API_URL', 'http://127.0.0.1:8000')
HEADERS = {'X-Review-Key': os.getenv('REVIEW_API_KEY', '')}

STATUS = {'pending': '待审核', 'escalation_approved': '升级待完成', 'approved': '已批准',
          'edited': '修改后批准', 'escalated': '已升级', 'rejected': '已拒绝'}
CATEGORY = {'parts': '备件咨询', 'warranty': '保修咨询', 'fault': '设备故障', 'safety': '安全风险',
            'injection': '注入风险', 'unknown': '未识别'}
ROUTE = {'auto_draft': '自动草稿', 'human_review': '转人工', 'escalation_pending': '需人工升级'}
ACTION = {'approve': '批准草稿', 'edit': '修改并批准', 'escalate': '批准升级', 'reject': '拒绝草稿'}
FEEDBACK = {'none': '无', 'wrong_section': '引用章节不符', 'unclear_policy': '政策不清晰',
            'missing_info': '信息缺失', 'business_data': '业务数据问题', 'wording': '表达问题', 'other': '其他'}
FIELDS = {'product_id': '产品型号', 'serial': '序列号', 'customer_id': '客户编号', 'part_id': '备件编号'}
OPEN_STATES = {'pending', 'escalation_approved'}
TRACE_FIELDS = ['trace_id', 'revision', 'intent_source', 'retrieval_status', 'evidence_audit',
                'model_calls', 'usage', 'events']

st.set_page_config(page_title='Ticket Copilot · 售后审核工作台', page_icon='🎫', layout='wide')
# Preserve Streamlit's original typography; only moderate header/sidebar spacing.
st.markdown('''<style>
[data-testid="stMainBlockContainer"] {padding-top: 2.5rem; max-width: 1500px;}
[data-testid="stMetric"] {padding: .35rem .15rem;}
[data-testid="stMetricValue"] {font-size: 1.75rem;}
[data-testid="stSidebar"] {border-right: 1px solid rgba(128,128,128,.18);}
[data-testid="stBaseButton-primary"], [data-testid="stFormSubmitButton"] button[kind="primary"] {
    background-color: #b45309; border-color: #b45309; color: white;
}
.st-key-tc_header {border-bottom: 1px solid rgba(128,128,128,.2); padding-bottom: .65rem;}
.st-key-tc_header [data-testid="stVerticalBlock"],
.st-key-tc_sidebar_status [data-testid="stVerticalBlock"],
.st-key-tc_filters [data-testid="stVerticalBlock"] {gap: .65rem;}
.st-key-tc_filters {border-top: 1px solid rgba(128,128,128,.2); padding-top: .8rem;}
[data-testid="stSidebar"] [data-testid="stSidebarHeader"] {height: 2.25rem; margin-bottom: 0;}
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {padding-top: .25rem;}
.tc-draft {white-space: pre-wrap; overflow-wrap: anywhere;}
.tc-citation {color: #808080;}
/* Streamlit 1.54 native clipboard button: keep it visible without hover. */
[data-testid="stCode"] div:has(> button[data-testid="stCodeCopyButton"]) {opacity: 1 !important;}
[data-testid="stCode"] button[data-testid="stCodeCopyButton"] {
    opacity: 1 !important; transform: scale(1) !important;
}
</style>''', unsafe_allow_html=True)

# These widget keys otherwise disappear when a conditional page is not rendered.
for key in ('demo_text', 'demo_product', 'demo_serial', 'demo_customer', 'demo_part'):
    if key in st.session_state:
        st.session_state[key] = st.session_state[key]


def label(mapping, value):
    return mapping.get(value, value or '—')


def request(method, path, **kwargs):
    try:
        response = httpx.request(method, API + path, headers=HEADERS, timeout=90, **kwargs)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as exc:
        st.error(f'请求失败（HTTP {exc.response.status_code}）：{exc.response.text[:1000]}')
    except (httpx.RequestError, ValueError):
        st.error('API 请求失败，请检查后端连接；写入结果不确定时请先刷新工单再操作。')
    return None


def check_api_health(max_attempts=8, retry_delay=1.0):
    for attempt in range(max_attempts):
        try:
            response = httpx.request('GET', API + '/health', headers=HEADERS, timeout=5.0)
            if response.is_success:
                health = response.json()
                if isinstance(health, dict) and health.get('status') == 'ok':
                    return health
        except (httpx.RequestError, ValueError):
            pass
        if attempt + 1 < max_attempts:
            time.sleep(retry_delay)
    return None


def show_overview(stats):
    if stats is None:
        st.warning('全库统计暂不可用。')
        return
    counts = stats.get('status', {})
    cards = [('工单总数', stats['tickets']), ('待审核', counts.get('pending', 0)),
             ('升级待完成', counts.get('escalation_approved', 0)),
             ('已批准 / 修改', counts.get('approved', 0) + counts.get('edited', 0)),
             ('已升级', counts.get('escalated', 0)), ('已拒绝', counts.get('rejected', 0))]
    for column, (name, value) in zip(st.columns(6), cards):
        column.metric(name, value, border=True)
    st.caption('全库当前状态 · 已批准不等于客户已收到回复或问题已解决。')


CITATION = re.compile(r'\[(?:[A-Za-z0-9_-]+#[A-Za-z0-9_.:-]+|tool:[A-Za-z0-9_.:-]+)\]')


def draft_html(text):
    # Escape every segment, including citation text. Ticket/LLM HTML is never trusted.
    parts = []
    offset = 0
    for match in CITATION.finditer(text):
        parts.append(html.escape(text[offset:match.start()]))
        parts.append('<span class="tc-citation">' + html.escape(match.group()) + '</span>')
        offset = match.end()
    parts.append(html.escape(text[offset:]))
    return '<div class="tc-draft">' + ''.join(parts) + '</div>'


def show_json(value):
    # st.code provides Streamlit's own browser-side clipboard control.
    st.code(json.dumps(value, ensure_ascii=False, indent=2), language='json', wrap_lines=True)


def review_display(ticket):
    status = ticket['status']
    action = {'edited': 'edit', 'approved': 'approve', 'rejected': 'reject',
              'escalated': 'escalate', 'escalation_approved': 'escalate'}.get(status)
    matches = [row for row in (ticket.get('feedback') or [])
               if row.get('ticket_id') == ticket['id'] and row.get('revision') == ticket['revision']
               and row.get('action') == action]
    record = matches[0] if len(matches) == 1 else {}
    text = None
    if status == 'edited':
        text = record.get('edited_draft')
    elif status == 'approved':
        text = ticket['result'].get('draft')
    return record, text if isinstance(text, str) and text.strip() else None


def show_review_outcome(ticket):
    status = ticket['status']
    record, text = review_display(ticket)
    if status in ('approved', 'edited'):
        st.markdown(f"**最终回复（{label(STATUS, status)} · 未发送）**")
        if text:
            st.markdown(draft_html(text), unsafe_allow_html=True)
        else:
            st.error('无法确认当前版本的最终回复，请核对审计记录。')
    else:
        st.info(label(STATUS, status) + ' · 无已批准的客户回复')
    if record:
        st.text(f"审核人：{record.get('reviewer') or '—'} · 审核时间（北京时间）：{local_time(record.get('created_at'))}")
        if record.get('note'):
            st.text('审核备注 / 原因：' + record['note'])
    elif status != 'edited':
        st.warning('无法唯一匹配当前版本的审核记录，请核对审计日志。')
    if status != 'approved':
        with st.expander('原始系统草稿与处理依据（审核前）'):
            show_initial_draft(ticket['result'])


def show_result(result, ticket=None):
    for column, name, value in zip(st.columns(3), ['工单分类', '优先级', '系统分流建议'],
                                   [label(CATEGORY, result.get('category')), result.get('priority', '—'),
                                    label(ROUTE, result.get('route'))]):
        column.metric(name, value, border=True)
    if ticket is None or ticket['status'] == 'pending':
        show_initial_draft(result)
    else:
        show_review_outcome(ticket)
    st.caption(f"Trace ID: {result.get('trace_id', '—')}")


def local_time(value):
    if not value:
        return '—'
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return stamp.astimezone(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M:%S')
    except (ValueError, TypeError):
        return '—'


def model_problem(result):
    if result.get('category') in ('safety', 'injection'):
        return ''
    for reason in result.get('reasons') or []:
        stage, _, detail = reason.partition(':')
        if stage in ('llm_unavailable', 'intent_unavailable'):
            step = '意图识别' if stage == 'intent_unavailable' else '草稿生成或核验'
            if 'timeout' in detail.lower():
                return step + '超时。请人工核实客户诉求和业务记录，勿直接使用系统回退文案。'
            return step + '未完成。请查看技术记录并人工核实，勿直接使用系统回退文案。'
    return ''


def fact_rows(result):
    rows = []
    identity = (result.get('identity_check') or {}).get('status')
    if identity == 'mismatch':
        return [{'核验项目': '登记信息', '结果': '不匹配，已停止关联查询', '核验时间': '—'}]
    if identity == 'unavailable':
        return [{'核验项目': '登记信息', '结果': '暂时无法核验', '核验时间': '—'}]
    if identity == 'matched':
        rows.append({'核验项目': '设备与客户登记', '结果': '匹配', '核验时间': '—'})
    facts = result.get('verified_facts') or []
    for item in sorted(facts, key=lambda f: f.get('source') != 'tool:check_stock'):
        if item.get('source') == 'tool:check_stock':
            qty = item.get('quantity')
            rows.append({'核验项目': '账面库存 · ' + str(item.get('part_id') or '—'),
                         '结果': f'{qty} 件' if type(qty) is int and qty >= 0 else '未确认',
                         '核验时间': local_time(item.get('checked_at'))})
        elif item.get('source') == 'tool:get_warranty':
            active = item.get('active')
            status = '有效' if active is True else '已到期' if active is False else '未确认'
            rows.append({'核验项目': '保修登记', '结果': f"{status} · 截止 {item.get('expires_on') or '—'}",
                         '核验时间': item.get('as_of') or '—'})
    return rows


def show_initial_draft(result):
    problem = model_problem(result)
    reasons = result.get('reasons') or []
    if problem:
        st.warning(problem)
        st.caption('未生成可直接使用的客户回复。原始回退内容见技术记录。')
        return
    notices = {
        'identity_mismatch': '登记信息不一致，请人工核对型号、序列号和客户编号。',
        'part_product_mismatch': '备件与产品不匹配，请核对备件编号。',
        'tool_unavailable': '业务系统查询失败，请人工核实。当前记录不能用于判断是否有货。',
        'tool_record_missing': '业务系统没有对应记录，请人工核实。无记录不能视为零库存。',
        'missing_fields': '等待补充信息，请使用同单补充功能。',
        'out_of_stock': '账面库存为零，请人工跟进补货安排。',
        'grounding_rejected': '生成内容未通过证据核验，请人工复核原始依据。',
        'insufficient_evidence': '手册依据不足，请人工核验。',
    }
    notice = next((message for key, message in notices.items() if key in reasons), '')
    if notice:
        st.warning(notice)
    elif result.get('refused'):
        st.warning('需要人工核验，请查看处理原因。')
    st.markdown('**回复草稿（未发送）**')
    st.markdown(draft_html(result.get('draft') or '已收单，请在审核工作台查看。'), unsafe_allow_html=True)
    for question in result.get('questions', []):
        st.warning(question)
    labels = result.get('reason_labels') or reasons
    if 'grounding_rejected' in reasons:
        labels = ['模型文案未通过证据核验，已弃用，请人工复核引用及业务事实'
                  if value == 'grounding_rejected' else value for value in labels]
    if labels and (not notice or len(reasons) > 1):
        st.write('处理原因：', '；'.join(map(str, labels)))


def show_evidence(result):
    with st.expander('证据与工具查询', expanded=False):
        st.markdown('**已核验事实（坐席内部）**')
        rows = fact_rows(result)
        if rows:
            st.dataframe(rows, hide_index=True, width='stretch')
            st.caption('库存查询时间为北京时间。保修登记使用业务日期。')
        else:
            st.caption('本次没有可展示的业务核验记录。')
        st.markdown('**原始引用及工具结果**')
        show_json({'evidence': result.get('evidence', []), 'tool_calls': result.get('tool_calls', [])})
    with st.expander('技术链路与模型用量'):
        trace = {key: result.get(key) for key in TRACE_FIELDS}
        trace.update({key: result.get(key) for key in ('reasons', 'identity_check', 'generated_clauses')})
        if model_problem(result):
            trace['fallback_draft'] = result.get('draft')
        show_json(trace)


def open_ticket(ticket_id):
    st.session_state.update(page='审核工作台', audit_selected=ticket_id, audit_status='全部',
                            audit_category='全部', audit_priority='全部', audit_route='全部', audit_search='')


# Each example uses known synthetic fixtures. The two exception cases are deliberate.
DEMO_EXAMPLES = [
    ('正常库存', '需要一个备件，仓库还能发吗', 'PRD-08', 'SN-0008', 'CUS-008', 'PART-08'),
    ('零库存', '请核查配件库存数量，缺货多久能补？', 'PRD-03', 'SN-0003', 'CUS-003', 'PART-03'),
    ('保修有效的设备', '备件有库存吗？', 'PRD-05', 'SN-0005', 'CUS-005', 'PART-05'),
    ('缺少备件编号', '替换件有货吗，我不知道备件编号', 'PRD-07', 'SN-0007', 'CUS-007', ''),
    ('备件与设备不匹配', '请核查备件库存数量', 'PRD-04', 'SN-0004', 'CUS-004', 'PART-08'),
    ('发货承诺边界', '配件有库存吗，能保证今天发货吗？', 'PRD-02', 'SN-0002', 'CUS-002', 'PART-02'),
]
DEMO_KEYS = ('demo_text', 'demo_product', 'demo_serial', 'demo_customer', 'demo_part')


def next_demo():
    if st.session_state.get('generation_future') is not None:
        return
    index = (st.session_state.get('demo_index', -1) + 1) % len(DEMO_EXAMPLES)
    st.session_state['demo_index'] = index
    st.session_state.update(dict(zip(DEMO_KEYS, DEMO_EXAMPLES[index][1:])))
    # A new example must not display the previous ticket's draft.
    st.session_state.pop('last_result', None)


def generate_ticket(payload):
    # Runs in a worker thread: no Streamlit API or session-state access here.
    # Exactly one POST per user submission; never retry an uncertain write.
    try:
        response = httpx.request('POST', API + '/tickets', headers=HEADERS, timeout=90, json=payload)
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict) or not result.get('ticket_id'):
            return None, '返回结果不完整，请先在审核工作台核对是否已创建工单。'
        return result, None
    except httpx.HTTPStatusError as exc:
        return None, f'生成请求失败（HTTP {exc.response.status_code}），请先核对工单列表再重试。'
    except (httpx.RequestError, ValueError):
        return None, '生成请求中断或超时，写入结果可能不确定，请先检查审核工作台。'


def finish_generation(future, payload):
    try:
        future.set_result(generate_ticket(payload))
    except Exception as exc:
        future.set_exception(exc)


def start_generation(payload):
    if st.session_state.get('generation_future') is not None:
        return
    future = Future()
    st.session_state.pop('last_result', None)
    st.session_state.pop('generation_error', None)
    # Register the task before sending the POST. No Streamlit calls occur between
    # registration and thread.start(), so a page rerun cannot orphan a sent request.
    st.session_state['generation_future'] = future
    try:
        Thread(target=finish_generation, args=(future, dict(payload)),
               name='ticket-generation', daemon=True).start()
    except Exception as exc:
        future.set_exception(exc)


def collect_generation():
    future = st.session_state.get('generation_future')
    if future is None or not future.done():
        return False
    try:
        result, error = future.result()
    except Exception:
        result, error = None, '生成任务异常，请先在审核工作台核对工单，再决定是否重试。'
    if result is not None:
        st.session_state['last_result'] = result
    else:
        st.session_state['generation_error'] = error
    st.session_state.pop('generation_future', None)
    return True


@st.fragment(run_every=1.0)
def generation_progress():
    if collect_generation():
        st.rerun()
    st.info('正在生成工单：检索手册、查询业务系统、检查护栏…')


def submit_page():
    st.subheader('提交工单')
    busy = st.session_state.get('generation_future') is not None
    st.button('载入备件演示示例', on_click=next_demo, disabled=busy)
    index = st.session_state.get('demo_index', -1)
    if index >= 0:
        st.caption(f'演示示例 {index + 1}/{len(DEMO_EXAMPLES)} · {DEMO_EXAMPLES[index][0]}（再次点击切换）')
    else:
        st.caption(f'共 {len(DEMO_EXAMPLES)} 个备件示例，可连续点击循环切换。')
    with st.form('ticket'):
        text = st.text_area('客户描述', key='demo_text', max_chars=8000)
        cols = st.columns(4)
        product = cols[0].text_input('产品型号', key='demo_product')
        serial = cols[1].text_input('序列号', key='demo_serial')
        customer = cols[2].text_input('客户编号', key='demo_customer')
        part = cols[3].text_input('备件编号', key='demo_part')
        submitted = st.form_submit_button('生成带引用的草稿', type='primary', disabled=busy)
    if submitted and not busy:
        if not text.strip():
            st.warning('请输入客户描述。')
        else:
            payload = {k: v.strip() for k, v in {'text': text, 'product_id': product, 'serial': serial,
                       'customer_id': customer, 'part_id': part}.items() if v.strip()}
            start_generation(payload)
            st.rerun()
    result = st.session_state.get('last_result')
    if result and not busy:
        st.success('工单已保存，可在审核工作台查看当前审核状态。')
        show_result(result)
        show_evidence(result)
        st.button('在审核工作台查看此工单', type='primary', on_click=open_ticket, args=(result['ticket_id'],))


def filter_tickets(tickets, status, category, priority, route, search, order):
    matches = []
    for ticket in tickets:
        result = ticket['result']
        payload = ticket['payload']
        haystack = ' '.join(str(value) for value in [ticket['id'], payload.get('text', ''),
                            *[payload.get(key, '') for key in FIELDS]]).casefold()
        if status != '全部' and label(STATUS, ticket['status']) != status:
            continue
        if category != '全部' and label(CATEGORY, result.get('category')) != category:
            continue
        if priority != '全部' and result.get('priority') != priority:
            continue
        if route != '全部' and label(ROUTE, result.get('route')) != route:
            continue
        if search.strip().casefold() not in haystack:
            continue
        matches.append(ticket)
    # API already orders newest first; Python stable sort preserves that tie-breaker.
    if order == '待办优先':
        matches.sort(key=lambda t: (0 if t['status'] == 'escalation_approved' else
                     1 if t['status'] == 'pending' else 2, t['result'].get('priority', 'P9')))
    elif order == '优先级优先':
        matches.sort(key=lambda t: t['result'].get('priority', 'P9'))
    elif order == '最早创建':
        matches.reverse()
    return matches


def reset_filters():
    st.session_state.update(audit_status='全部', audit_category='全部', audit_priority='全部',
                            audit_route='全部', audit_search='', audit_order='待办优先')


def supplement_form(ticket):
    with st.expander('同单补充 / 重新核验'):
        with st.form(f"supplement_{ticket['id']}_{ticket['revision']}"):
            st.caption('只填写需要补充的字段。更换设备或客户时，请重新填写全部关联字段。')
            cols = st.columns(2)
            fields = {key: cols[i % 2].text_input(name) for i, (key, name) in enumerate(FIELDS.items())}
            additional = st.text_area('补充说明', max_chars=2000)
            submitted = st.form_submit_button('补充并重新核验')
        if submitted:
            patch = {key: value.strip() for key, value in fields.items() if value.strip()}
            if additional.strip():
                patch['text'] = additional.strip()
            if not patch:
                st.warning('请至少填写一项补充内容。')
                return
            with st.spinner('正在重新核验…'):
                response = request('POST', f"/tickets/{ticket['id']}/supplements", json={
                    'expected_revision': ticket['revision'], 'request_id': str(uuid.uuid4()),
                    'reviewer': 'demo-seat', 'fields': patch})
            if response:
                st.session_state['audit_notice'] = '补充已保存，新版本已加载。'
                st.rerun()


def review_form(ticket):
    result = ticket['result']
    if ticket['status'] not in OPEN_STATES:
        st.info('工单审核已完成，当前为只读详情。')
        return
    escalation_only = ticket['status'] == 'escalation_approved' or result.get('category') == 'safety'
    actions = ['escalate'] if escalation_only else ['approve', 'edit', 'escalate', 'reject']
    if result.get('refused') and 'approve' in actions:
        actions.remove('approve')
    approved_reason = next((entry.get('note') or '' for entry in reversed(ticket.get('feedback', []))
                            if entry.get('action') == 'escalate'), '')
    if escalation_only:
        st.warning('安全工单或已批准升级的工单只能执行升级流程。')
    with st.form(f"review_{ticket['id']}_{ticket['revision']}_{ticket['status']}"):
        reviewer = st.text_input('审核人', 'demo-reviewer', max_chars=100)
        action = st.selectbox('操作', actions, format_func=lambda value: ACTION[value])
        edited = st.text_area('修改草稿（仅修改并批准时使用；请保留引用）', '' if model_problem(result) else result.get('draft', ''),
                              max_chars=8000, disabled=escalation_only)
        reason = st.text_input('审核备注 / 升级原因', value=approved_reason, max_chars=2000,
                               disabled=ticket['status'] == 'escalation_approved' and bool(approved_reason))
        reason_code = st.selectbox('结构化反馈原因', list(FEEDBACK), format_func=lambda value: FEEDBACK[value])
        confirmed = st.checkbox('我已核查证据，确认执行本次审核操作')
        submitted = st.form_submit_button('提交人工审核', type='primary')
    if submitted:
        if not confirmed or not reviewer.strip() or (action == 'escalate' and not reason.strip()):
            st.warning('请填写审核人、必要的升级原因，并确认操作。')
            return
        with st.spinner('正在提交审核…'):
            response = request('POST', f"/tickets/{ticket['id']}/review", json={
                'action': action, 'reviewer': reviewer.strip(), 'expected_revision': ticket['revision'],
                'reason_code': reason_code, 'reason': reason, 'edited_draft': edited if action == 'edit' else None,
                'confirmed': confirmed})
        if response:
            st.session_state['audit_notice'] = '审核已保存：' + label(STATUS, response.get('status'))
        else:
            # A 503 escalation response can still have committed the approval.
            st.session_state['audit_warning'] = '审核请求未确认成功，已自动刷新，请核对当前状态后再操作。'
        st.session_state['audit_reset_status'] = True
        st.session_state['audit_focus'] = ticket['id']
        st.rerun()


def detail_panel(ticket):
    result = ticket['result']
    with st.container(border=True):
        st.subheader('工单详情')
        st.caption(f"{ticket['id']} · 版本 v{ticket['revision']} · {label(STATUS, ticket['status'])} · "
                   f"创建时间（北京时间）：{local_time(ticket.get('created_at'))}")
        st.markdown('**客户描述**')
        st.text(ticket['payload'].get('text', ''))
        for column, (key, name) in zip(st.columns(4), FIELDS.items()):
            column.caption(name)
            column.write(ticket['payload'].get(key) or '—')
        show_result(result, ticket=ticket)
        show_evidence(result)
        if ticket['status'] == 'pending':
            supplement_form(ticket)
        st.subheader('人工审核')
        review_form(ticket)
        with st.expander('审计日志与反馈记录'):
            show_json({'audit': ticket.get('audit', []), 'feedback': ticket.get('feedback', []),
                     'field_sources': ticket.get('field_sources', {})})
        with st.expander('历史版本'):
            versions = ticket.get('revisions', [])
            if versions:
                st.dataframe([{'版本': v.get('revision'), 'Trace ID': v.get('trace_id'),
                               '创建时间（UTC）': v.get('created_at')} for v in versions], hide_index=True)
            else:
                st.caption('暂无版本记录。')


def audit_page():
    if st.session_state.pop('audit_reset_status', False):
        st.session_state['audit_status'] = '全部'
    focus = st.session_state.pop('audit_focus', None)
    if focus:
        st.session_state['audit_selected'] = focus
    notice = st.session_state.pop('audit_notice', None)
    if notice:
        st.success(notice)
    warning = st.session_state.pop('audit_warning', None)
    if warning:
        st.warning(warning)
    with st.sidebar:
        with st.container(key='tc_filters', gap='small'):
            st.subheader('工单筛选')
            status = st.selectbox('审核状态', ['全部', *STATUS.values()], key='audit_status')
            category = st.selectbox('工单分类', ['全部', *CATEGORY.values()], key='audit_category')
            priority = st.selectbox('优先级筛选', ['全部', 'P0', 'P1', 'P2'], key='audit_priority')
            route = st.selectbox('系统分流建议', ['全部', *ROUTE.values()], key='audit_route')
            search = st.text_input('搜索工单', placeholder='编号、描述、产品或客户', key='audit_search')
            order = st.selectbox('排序方式', ['待办优先', '最新创建', '最早创建', '优先级优先'], key='audit_order')
            st.button('重置筛选', on_click=reset_filters)
    heading, refresh = st.columns([4, 1])
    heading.subheader('审核总览')
    refresh.button('刷新审核列表')  # Every widget interaction reruns the active page and fetches fresh data.
    show_overview(request('GET', '/analytics'))
    tickets = request('GET', '/tickets')
    if tickets is None:
        return
    matches = filter_tickets(tickets, status, category, priority, route, search, order)
    st.subheader(f'工单列表（{len(matches)} / {len(tickets)}）')
    st.caption('列表及筛选范围：接口返回的最近 100 条工单；上方指标为全库统计。')
    if not matches:
        st.info('暂无符合条件的工单。' if tickets else '暂无工单，请先提交一条。')
        return
    st.dataframe([{'工单编号': t['id'][:8], '客户描述': t['payload'].get('text', '')[:100],
                   '产品': t['payload'].get('product_id') or '—', '分类': label(CATEGORY, t['result'].get('category')),
                   '优先级': t['result'].get('priority'), '审核状态': label(STATUS, t['status']),
                   '系统分流建议': label(ROUTE, t['result'].get('route')), '版本': t['revision'],
                   '创建时间（北京时间）': local_time(t.get('created_at'))} for t in matches], hide_index=True,
                 width='stretch', height=min(420, 38 + 35 * len(matches)))
    by_id = {t['id']: t for t in matches}
    if st.session_state.get('audit_selected') not in by_id:
        st.session_state['audit_selected'] = matches[0]['id']
    selected_id = st.selectbox('查看工单详情', list(by_id), key='audit_selected',
                               format_func=lambda key: f"{key[:8]} · {label(STATUS, by_id[key]['status'])} · "
                               f"{by_id[key]['payload'].get('text', '')[:50]}")
    # Always use the latest detail response, not the stale list snapshot, for write actions.
    details = request('GET', f'/tickets/{selected_id}')
    if details:
        detail_panel(details)


def analytics_page():
    st.subheader('PoC 统计')
    stats = request('GET', '/analytics')
    if stats is None:
        return
    show_overview(stats)
    calls = stats.get('tool_calls', 0)
    failures = stats.get('tool_failures', 0)
    mean = stats.get('mean_agent_ms')
    columns = st.columns(3)
    columns[0].metric('工具调用', calls, border=True)
    columns[1].metric('工具失败', failures, border=True)
    columns[2].metric('平均 Agent 耗时', f'{mean:.1f} ms' if mean is not None else '—', border=True)
    st.caption('仅当前合成 PoC 数据；不同运行模式可能混合统计，不代表真实业务收益。')
    for name, values, mapping in [('审核动作', stats.get('review_actions', {}), ACTION),
                                  ('转人工及处理原因', stats.get('reasons', {}), {}),
                                  ('修改原因', stats.get('edit_reasons', {}), FEEDBACK)]:
        st.markdown(f'**{name}**')
        if values:
            st.dataframe([{'项目': label(mapping, key), '次数': value} for key, value in
                          sorted(values.items(), key=lambda entry: -entry[1])], hide_index=True, width='stretch')
        else:
            st.caption('暂无数据。')


collect_generation()
with st.container(key='tc_header', gap='small'):
    st.title('Ticket Copilot · 售后审核工作台')
    st.caption('制造业售后 PoC · 全部为合成数据 · 回复仅为草稿，不会自动发送')
    page = st.radio('工作台导航', ['审核工作台', '提交工单', 'PoC 统计'], horizontal=True, key='page',
                    label_visibility='collapsed')
if st.session_state.get('generation_future') is not None:
    generation_progress()
elif st.session_state.get('generation_error'):
    st.error(st.session_state['generation_error'])
with st.sidebar:
    with st.container(key='tc_sidebar_status', gap='small'):
        st.subheader('运行状态')
        with st.spinner('正在检查 API 连接…'):
            health = check_api_health()
        if health:
            st.success('API 已连接')
            st.caption('模型模式：' + str(health.get('provider', '—')))
            st.caption('检索模式：' + str(health.get('retrieval_backend', '—')))
        else:
            st.error('API 暂未就绪')
            st.button('重新检查连接')
        st.caption('安全工单须人工批准升级。')
if not health:
    st.warning('后端暂不可用，请检查服务或重新检查连接。')
    st.stop()
if not HEADERS['X-Review-Key']:
    st.error('未配置 REVIEW_API_KEY，请检查服务环境后重试。')
    st.stop()
if page == '审核工作台':
    audit_page()
elif page == '提交工单':
    submit_page()
else:
    analytics_page()
