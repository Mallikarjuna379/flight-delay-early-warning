"""Run from the repository root. Use --clean if the monthly files are already present."""
import argparse
from src.prepare import prepare
from src.analysis import analyse
from src.risk import experiment
from src.checks import verify
from src.replay import pair_on_date, backtest

if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--raw',default='data/raw')
    parser.add_argument('--clean',action='store_true',help='Reuse checked partitions and audit files')
    args = parser.parse_args()
    if not args.clean:
        print(prepare(args.raw))
    analyse()
    results, model = experiment()
    print(results[['period','method','recall','precision','auc','brier']].to_string(index=False))
    print(verify())
    print(pair_on_date().query("month == 0").to_string(index=False))
    additional, _ = backtest()
    print(additional.query("threshold == 0.30").to_string(index=False))
