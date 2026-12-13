# Pump.fun Paper Sprint: Sharpest 6h Trader Wins

[![make.fun](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/Anuelss/makefun-pump-paper-sprint-6h/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/leaderboard)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/Anuelss/makefun-pump-paper-sprint-6h/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)

Entry for the make.fun bounty "Pump.fun Paper Sprint: Sharpest 6h Trader
Wins" (https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe).
Paper trading only: 10 SOL of simulated capital on the house
pumpfun-replay/v2 harness, ranked on net PnL after fees. No real wallet,
funds, or transactions.

Strategy (`main.py`, pure Python stdlib): wait for proof of a crowd on a
fresh curve (many distinct buyers, buy-dominated recent flow, price up
moderately but not vertical, creator has not sold), stake small under the
harness size cap, and exit mechanically — take profit, trailing stop,
hard stop, stall/time exits, creator-dump exit. A pacing layer caps total
entries near the guardrail target (>=20 distinct round trips) and loosens
the filter late in the window with tiny filler probes if needed; a
drawdown brake shrinks stakes if equity sags.
