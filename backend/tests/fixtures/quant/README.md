# Quantitative test fixtures

Small synthetic files, made by hand for the tests. None of it is PSX, SBP or FRED data (the numbers are invented; only the
shape of each answer follows the real service).

| File | Used by | Content |
|---|---|---|
| `linear_25.csv` | `test_indicators.py` (hand-checked values) | 25 business days ending 2026-11-10: close 100, 101 ... 124; open = close - 0.5; high = close + 1; low = close - 1; volume 1000, 1010 ... 1240 |
| `benchmark_25.csv` | same | an index closing 1000, 1005 ... 1120 on the same days |
| `historical_sample.html` | `test_sources.py` | a `/historical` answer: header row, two good rows, one row whose date cannot be read |
| `frankfurter_sbp_sample.json` | `test_macro.py` | Frankfurter v2 array: two USD/PKR rates and one identity row |
| `fred_observations_sample.json` | `test_macro.py` | FRED `series/observations` JSON with one missing value (".") |
