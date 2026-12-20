# Scoped reporting evidence

Offline synthetic fixtures. Reproduce with `.venv/bin/python -m pytest -q --disable-socket tests/stages/test_s21_reporting.py -k 'not browser'`. No original documents or private IDs are included.

| Scenario | Observed through the shared query or local HTTP adapter |
|---|---|
| CFO, saved brief | CSV scheduled 2900 cents, settled 0, estimated total N/A after one subsequent simulated settlement |
| Editor opening copied CFO link | HTTP 403 |
| CFO after export grant withdrawal | HTTP 403, no download parameters on a fresh brief |
| Auditor, intake action filter | Two receipt links on the first page, five distinct event rows in descending order in CSV. A sixth later event stayed outside the cut |
| Auditor with exports disabled or grant withdrawn | HTTP 403 on the original URL |
| Unknown export type or submitted row | HTTP 403 or 422 respectively |
| Blind VP | Audit download query denied |
| Scoped CFO | Visible overdue 2900 cents. Hidden invoice, earlier week and amount absent from the page and CSV |
| Four-week synthetic maturity cohorts | 1/2 and 9/10 combined to 10/12. No observations gave N/A. Three known misses gave 0/3 |
| External verification | Eight-hour target breached. Claim, follow-up and reassignment retained the deadline. A 27-hour target changed the warning to approaching |
