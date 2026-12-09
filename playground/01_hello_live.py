"""First real call: typed result through both models. Run from repo root: .venv/bin/python playground/01_hello_live.py [sonnet]
✅ 2026-12-09 SONNET -> 25 (correct), traced in Langfuse. QWEN -> 25 (correct), ~9s."""
import sys
from lab import *

model = SONNET if "sonnet" in sys.argv[1:] else QWEN
with live(model, max_calls=5):
    n = invoke(ReturnType(int), task="How many prime numbers are below `limit`?", limit=100)
print(model, "->", n)
