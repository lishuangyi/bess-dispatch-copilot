"""The agent's brain for the day-end decision (experiment 1).

Each delivery day D, at bess's first gate (D-1 08:00), the agent decides how much stored energy the battery holds at
the end of D, i.e. carries into D+1: one of bess's seven grid levels. bess's MILP then plans the day to that level
(bess's grid plans) and bess's delivery replay and ledger settle it. bess itself decides the same thing with a fitted
Q layer (the project's candidate), a fixed 1.00 MWh rule or a free end.

The agent reads a situation brief built from gate-time information only (price forecasts of D and D+1, recent
prices, calendar, weather forecasts, reserve markets, an approximate value of every option on the forecast) without
dates, writes its assessment and reasoning, and chooses the level. See docs/brain_experiment.md.
"""
