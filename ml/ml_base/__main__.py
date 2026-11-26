import argparse
import json
from .store import autopsy_summary, connect, DEFAULT_DB, shadow_metrics
p=argparse.ArgumentParser(description="CryptoBot isolated ML research scaffold")
p.add_argument("command",choices=["init-db","train","status","historical"])
p.add_argument("--db",default=str(DEFAULT_DB))
p.add_argument("--output")
p.add_argument("hist_args",nargs=argparse.REMAINDER)
a=p.parse_args()
if a.command=="historical":
    from .historical.cli import main as hist_main
    raise SystemExit(hist_main(a.hist_args))
if a.command=="init-db":
    c=connect(a.db); c.close(); print("ML event DB ready:",a.db)
elif a.command=="status":
    from .shadow import readiness
    try:
        from . import strategy_performance as _sp
        sp = _sp.strategy_performance_by_regime(db_path=a.db)
    except Exception:
        sp = {}
    print(json.dumps({"readiness":readiness(a.db),
                      "shadow_metrics":shadow_metrics(a.db),
                      "paper_autopsy":autopsy_summary(a.db),
                      "strategy_performance": sp},indent=2))
else:
    from .train import train
    try:
        train(a.db, a.output)
    except (ValueError, ImportError) as e:
        p.exit(2, f"Training stopped: {e}\n")
