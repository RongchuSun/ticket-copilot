"""Compare already-measured provider reports; never fills missing results."""
import json
import sys
from pathlib import Path


def main(paths):
    reports = [json.loads(Path(p).read_text()) for p in paths]
    fingerprints = {(r['corpus_sha256'], r['golden_sha256'], r['config_sha256']) for r in reports}
    if len(fingerprints) != 1:
        raise SystemExit('Reports use different corpus/golden/config versions; rerun before comparing.')
    selected = [{mode: tuple(row['id'] for row in exp['rows']) for mode, exp in r['experiments'].items()} for r in reports]
    if any(s != selected[0] for s in selected[1:]):
        raise SystemExit('Reports have different evaluated IDs or modes; compare matching cohorts only.')
    def label(report, mode):
        agent = report['experiments'][mode].get('agent_class', 'unrecorded')
        return f"{report['provider']} / {agent}"

    print('| Provider / Agent | Mode | Triage | Refusal | P50 ms | P95 ms | USD/ticket |')
    print('|---|---|---:|---:|---:|---:|---:|')
    for report in reports:
        for mode, experiment in report['experiments'].items():
            m = experiment['metrics']
            print(f"| {label(report, mode)} | {mode} | {m['triage_accuracy']} | {m['refusal_accuracy']} | {m['p50_latency_ms']} | {m['p95_latency_ms']} | {m['mean_estimated_usd']} |")
    if any('task_success_rate_e1' in e['metrics'] for r in reports for e in r['experiments'].values()):
        print('\n| Provider / Agent | Mode | Legacy task | E1 task | Attempt match (all) | Zero pass/expected |')
        print('|---|---|---:|---:|---:|---:|')
        for report in reports:
            for mode, entry in report['experiments'].items():
                m = entry['metrics']
                zero = (f"{m['zero_attempt_pass_n']}/{m['zero_attempt_expected_n']}"
                        if 'zero_attempt_expected_n' in m else 'N/A')
                print(f"| {label(report, mode)} | {mode} | {m.get('task_success_rate', 'N/A')} | "
                      f"{m.get('task_success_rate_e1', 'N/A')} | "
                      f"{m.get('tool_attempt_exact_match_all', 'N/A')} | {zero} |")
    if any('task_success_rate_e2' in e['metrics'] for r in reports for e in r['experiments'].values()):
        print('\n| Provider / Agent | Mode | E1 task | E2 task | Route compliance | Single-target coverage |')
        print('|---|---|---:|---:|---:|---:|')
        for report in reports:
            for mode, entry in report['experiments'].items():
                m = entry['metrics']
                print(f"| {label(report, mode)} | {mode} | {m.get('task_success_rate_e1', 'N/A')} | "
                      f"{m.get('task_success_rate_e2', 'N/A')} | {m.get('route_compliance_e2', 'N/A')} | "
                      f"{m.get('route_single_target_coverage_e2', 'N/A')} |")
    if any('e3' in e['metrics'] for r in reports for e in r['experiments'].values()):
        print('\n| Provider / Agent | Mode | Intent valid | Pipeline failures | Failed but E2 passed | Draft rejected |')
        print('|---|---|---:|---:|---:|---:|')
        for report in reports:
            for mode, entry in report['experiments'].items():
                e = entry['metrics'].get('e3', {})
                print(f"| {label(report, mode)} | {mode} | {e.get('intent_valid_rate', 'N/A')} | "
                      f"{e.get('pipeline_failure_n', 'N/A')} | {e.get('failure_e2_pass_n', 'N/A')} | "
                      f"{e.get('draft_rejection_n', 'N/A')} |")
    if any('e4' in e['metrics'] for r in reports for e in r['experiments'].values()):
        print('\n| Provider / Agent | Mode | Ordinary R@5 | MRR@5 | Answered | Extra citations | Exact supported |')
        print('|---|---|---:|---:|---:|---:|---:|')
        for report in reports:
            for mode, entry in report['experiments'].items():
                e = entry['metrics'].get('e4', {})
                print(f"| {label(report, mode)} | {mode} | {e.get('recall_at_5', 'N/A')} | "
                      f"{e.get('mrr_at_5', 'N/A')} | {e.get('answered_n', 'N/A')} | "
                      f"{e.get('extra_citation_rate', 'N/A')} | {e.get('exact_supported_rate', 'N/A')} |")


if __name__ == '__main__':
    if len(sys.argv) < 3:
        raise SystemExit('Usage: python -m eval.compare report_openai.json report_local.json')
    main(sys.argv[1:])
