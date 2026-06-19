# buggy-calculator

A deliberately tiny project used to demo Otto. `calc/calculator.py` has one bug:
`multiply` adds instead of multiplies, so `test_multiply` fails.

Run the tests to see the failure:

```bash
cd examples/buggy_calculator
pytest -q
```

Then point Otto at it:

```bash
otto fix examples/buggy_calculator --issue "test_multiply fails: multiply() returns the sum instead of the product"
```

Otto will read the repo, plan the fix, edit `calc/calculator.py`, re-run `pytest`,
confirm it passes, and commit the change on a new branch.
