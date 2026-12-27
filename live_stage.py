"""The LIVE stage ladder (in SOL). The effective limit = min(stage limit, value from .env).

The promotion is only suggested; a human confirms it. A bad/missing state file = stage 1.
"""

import json
import os
from collections import namedtuple

StageCaps = namedtuple("StageCaps", "trade_sol max_open loss_sol drawdown_sol")

STAGES = {
    1: StageCaps(0.02, 1, 0.05, 0.03),
    2: StageCaps(0.05, 1, 0.10, 0.06),
    3: StageCaps(0.05, 2, 0.15, 0.10),
}
CLEAN_TRADES_FOR_PROMOTION = 20


def effective_limits(stage, env):
    if stage not in STAGES:
        raise ValueError(f"LIVE_STAGE={stage!r} - allowed: {sorted(STAGES)}")

    def pick(cap, val):
        return cap if val is None or val <= 0 else min(cap, val)
    return StageCaps(*(pick(c, v) for c, v in zip(STAGES[stage], env)))


class StageState:
    def __init__(self, path):
        self.path = path
        self.reload()

    def reload(self):
        path = self.path
        self.stage, self.clean_streak, self.history = 1, 0, []
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            stage = d.get("stage")
            streak = d.get("clean_streak", 0)
            history = d.get("history", [])
            if (type(stage) is int and stage in STAGES and type(streak) is int
                    and streak >= 0 and isinstance(history, list)
                    and all(isinstance(s, str) for s in history)):
                self.stage, self.clean_streak, self.history = stage, streak, history
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(dict(stage=self.stage, clean_streak=self.clean_streak,
                           history=self.history[-50:]), f)
        os.replace(tmp, self.path)

    def record_trade(self, clean):
        self.clean_streak = self.clean_streak + 1 if clean else 0

    def promotion_suggested(self, n=CLEAN_TRADES_FOR_PROMOTION):
        return self.stage < max(STAGES) and self.clean_streak >= n

    def confirm_promotion(self):
        if not self.promotion_suggested():
            return False
        self.history.append(f"promote {self.stage}->{self.stage + 1}")
        self.stage, self.clean_streak = self.stage + 1, 0
        return True

    def demote(self, reason):
        self.history.append(f"demote {self.stage}: {reason}")
        self.stage, self.clean_streak = max(1, self.stage - 1), 0
