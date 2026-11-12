import argparse
from .store import connect, DEFAULT_DB
p=argparse.ArgumentParser(description="CryptoBot isolated ML research scaffold")
p.add_argument("command",choices=["init-db","train"])
p.add_argument("--db",default=str(DEFAULT_DB))
p.add_argument("--output")
a=p.parse_args()
if a.command=="init-db":
    c=connect(a.db); c.close(); print("ML event DB ready:",a.db)
else:
    from .train import train
    try:
        train(a.db, a.output)
    except (ValueError, ImportError) as e:
        p.exit(2, f"Training stopped: {e}\n")
