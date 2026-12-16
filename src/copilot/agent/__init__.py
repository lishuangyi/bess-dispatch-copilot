"""Phase 8: the automated BESS system with an LLM brain (docs/brain_system.md).

plant.py   client of the deterministic tool server (scripts/agent/plant.py, bess's interpreter)
check.py   the independent validator applied to every DA draft, and the simulated approval service
brain.py   the decision protocol (investigate -> decide), its schemas, and the deterministic brains
run.py     the orchestrator on the simulated gate clock, the hash-chained trace, the delivery replay
"""
