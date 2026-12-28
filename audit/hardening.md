# regression integration record

The [pre-merge inventory](before_v10_vs_v11_checklist.json) records the full
failed-probe ledger and SHA-256 of each selected upstream patch. The count is
by test and project. Seven other failures concern a separate solver and four
concern a separate geometry project. Neither is a dependency here.

| regression project | Shipped package | Corrected behavior | Test fixtures |
|---|---|---|---|
| agent-governor | [agent_governor](../agent_governor) | Preserve the raw byte cap before stripping a leading BOM. Flush stdout before exit. | [tests](../tests) |
| receipt-guard | [receipt_guard](../receipt_guard) | Accept BOM and CR lines, require paired quotes on watched fields, handle a closed pipe. | [tests](../qa/receipt-guard/tests) |
| asof-trace | [asof](../asof) | Protect the input including aliases, handle a closed pipe. | [tests](../qa/asof-trace/tests) |
| merge-budget | [mergebudget](../mergebudget) | Treat a failed JSON flush as an I/O error. | [tests](../qa/merge-budget/tests) |

All four sets of upstream unit test files are preserved. Each suite runs from
its fixture root with the release packages on the import path. Only the test
helpers required for ReceiptGuard calibration and paired fixtures are included.
The CLI module and console script use the same flush handler. The original
governor HTML round-trip and bundle probes now read freshly staged v1.2 results
and exercise the new renderer. Their escaping and byte comparisons remain
mandatory. The other three probe modules are unchanged.

The [required IDs](../qa/required.json) come from the hardened unit and
post-fix probe ledgers. The runner rejects missing IDs, skips, expected
failures and unsuccessful assertions. The original [ungoverned scenarios](before_e2e_failures.json)
are separate from the regression probes and the benchmark. They drive both standalone
and unified CLI replay.
