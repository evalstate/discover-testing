# Live evidence

`2026-07-31-final/` contains the checked-in output of the final integration
run described in the repository report. Other timestamped local runs are
ignored.

Regenerate the raw server matrix from the workspace root:

```bash
python integration/run_live_matrix.py \
  --config integration/live-matrix.json \
  --window 1.5 \
  --evidence-dir integration/evidence/2026-07-31-final/raw
```
