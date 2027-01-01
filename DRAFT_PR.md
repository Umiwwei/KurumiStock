# Draft PR: tools/marketdata/test_convert.py - Add 3 boundary condition tests

## Changes
- Added `test_binance_empty_input_zip`: Tests empty zip file handling
- Added `test_databento_invalid_side_is_rejected`: Tests invalid side value rejection
- Added `test_databento_missing_required_columns`: Tests missing required columns error
- Added `test_binance_negative_or_zero_price_is_rejected`: Tests invalid price handling

## Verification
All 22 tests pass:
```
Ran 22 tests in 0.018s

OK
```

## Commits
- `8e0c9d6f` - tools/marketdata/test_convert.py: add 3 boundary tests for empty zip, invalid side, and negative/zero price
- `95aad774` - chore: add DRAFT_PR.md for tools/marketdata/test_convert.py tests
