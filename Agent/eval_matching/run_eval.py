"""Instance-level matching evaluation runner: compares the ground truth
(component_instance_gt.json) against the component_usage of a matching run.

Usage:
  python -m Agent.eval_matching.run_eval --pred-dir output_test/_verify
"""
import argparse
import json
from pathlib import Path

from Agent.eval_matching.scoring import score_predictions

_SAMPLES = ['01_cart', '02_chat', '03_music', '04_login', '05_news',
            '06_task_management', '07_movie_search', '08_pedometer_tabs',
            '09_target_setting', '10_login_bottom']


def _load_gt(gt_path: Path) -> dict:
    return json.load(open(gt_path, encoding='utf-8'))["samples"]


def _load_pred(pred_dir: Path, samples) -> dict:
    out = {}
    for s in samples:
        cu = pred_dir / s / 'component_usage.json'
        if not cu.exists():
            out[s] = []
            continue
        data = json.load(open(cu, encoding='utf-8'))
        out[s] = data.get('component_usage', [])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--pred-dir', required=True)
    ap.add_argument('--iou-threshold', type=float, default=0.3)
    args = ap.parse_args()

    here = Path(__file__).resolve().parent
    gt = _load_gt(here / 'component_instance_gt.json')
    pred = _load_pred(Path(args.pred_dir), _SAMPLES)
    rep = score_predictions(gt, pred, args.iou_threshold)

    print('=== 聚合 ===')
    for k, v in rep['aggregate'].items():
        print(f'  {k}: {v}')
    print()
    print('=== 分样本（命名召回 / count 精确 / 漏标 / 误标） ===')
    for s in _SAMPLES:
        r = rep['samples'][s]
        miss = ','.join(r['name_miss']) or '-'
        extra = ','.join(r['name_extra'][:6]) or '-'
        print(f"  {s:20s} recall={r['name_recall']:>6s} count_exact={r['count_exact']}/{len(r['name_hit'])}  miss=[{miss}]  extra=[{extra}]")
    print()
    print('=== 同名组件的实例数误差（count_gt vs count_pred） ===')
    for s in _SAMPLES:
        for d in rep['samples'][s]['details']:
            if d['count_error'] != 0:
                print(f"  {s}/{d['component']}: GT={d['count_gt']} pred={d['count_pred']} error={d['count_error']}")
    here_out = here / 'instance_report.json'
    here_out.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'\n报告已写: {here_out}')


if __name__ == '__main__':
    main()
