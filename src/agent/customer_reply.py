"""Customer-facing wording for verified business queries in the synthetic PoC."""
import re


def customer_reply(state, evidence):
    """Return None to preserve the original draft for unsupported cases."""
    if state.get('injection') or state['category'] not in ('parts', 'warranty'):
        return None
    intents = set(state['plan']['intents'])
    if not intents or not intents <= {'parts', 'warranty'}:
        return None
    reasons = set(state['reasons'])
    if state['refused']:
        if reasons == {'identity_mismatch'} and [row['id'] for row in evidence] == ['policy#tools']:
            return ('您好，设备登记信息与本次提供的信息不一致，已暂停查询。'
                    '请核对设备型号、序列号和客户编号，以便人工核验。 [policy#tools]')
        if (reasons == {'missing_fields'} and intents == {'parts'}
                and state['plan'].get('missing_fields') == ['part_id']
                and len(evidence) == 1 and evidence[0].get('section') == 'parts'):
            return f"您好，请确认需要查询的备件编号，以便核对该型号的库存。 [{evidence[0]['id']}]"
        return None
    if reasons - {'out_of_stock', 'grounding_rejected'}:
        return None
    if 'grounding_rejected' in reasons:
        # Render only independently verified facts. Routing and reasons remain in guardrail.
        if (state.get('identity_check', {}).get('status') != 'matched'
                or state.get('generated_clauses') != []
                or not evidence or any(row.get('active') is not True for row in evidence)):
            return None
        if any(not call.get('ok') for call in state['tool_calls']):
            return None
        if 'parts' in intents:
            stock_rows = [call.get('result') or {} for call in state['tool_calls']
                          if call.get('name') == 'check_stock']
            registered = [call.get('result') or {} for call in state['tool_calls']
                          if call.get('name') == 'get_warranty']
            if len(stock_rows) != 1 or len(registered) != 1 or not registered[0].get('found'):
                return None
            if registered[0].get('part_id') != stock_rows[0].get('part_id'):
                return None
    sources = {row['section']: row for row in evidence if row.get('section') in intents}
    if set(sources) != intents or len(evidence) != len(sources):
        return None
    records = {call['name']: call['result'] for call in state['tool_calls']
               if call.get('ok') and (call.get('result') or {}).get('found')}
    lines = []
    if 'parts' in intents:
        stock = records.get('check_stock', {})
        part, qty = stock.get('part_id'), stock.get('quantity')
        row = sources['parts']
        if not part or type(qty) is not int or qty < 0 or (qty == 0) != ('out_of_stock' in reasons):
            return None
        if not row.get('product_id') or not re.search(r'标准备件为\s*' + re.escape(part) + r'(?![\w-])', row['text']):
            return None
        lines.append(f"备件 {part} 当前库存：{qty} 件（账面数量）。 [tool:check_stock]")
        lines.append(f"{row['product_id']} 对应的标准备件为 {part}。 [{row['id']}]")
        if qty == 0:
            lines.append('目前没有现货，暂时无法确认发货日期，补货安排需由售后人员核实。'
                         f" [{row['id']}]")
        else:
            lines.append('库存不代表预留或发货承诺，实际可用数量和发货时间仍需仓库确认。 [tool:check_stock]')
    if 'warranty' in intents:
        info = records.get('get_warranty', {})
        if type(info.get('active')) is not bool or not info.get('expires_on') or not info.get('as_of'):
            return None
        if not all(term in sources['warranty']['text'] for term in ('截止当日仍有效', '人工核验损坏原因和凭证')):
            return None
        status = '仍在保修期内' if info['active'] else '已过保修期'
        lines.append(f"截至 {info['as_of']}，您的设备{status}，登记的保修截止日期为 {info['expires_on']}。"
                     ' [tool:get_warranty]')
        lines.append('保修截止当日仍有效。是否符合免费维修条件，还需人工核验损坏原因和凭证。'
                     f" [{sources['warranty']['id']}]")
    return '您好，' + '\n\n'.join(lines)
