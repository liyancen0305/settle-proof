# Synthetic finance examples

Identifiers and evidence text are omitted. Reproduce with the corresponding cases in `tests/stages/test_s20_finance.py`. No real payments or savings are represented.

| Evidence | Scoped observations | Reconciliation |
|---|---|---|
| test_f57_history | Chicago week of 2027-01-04, one plan for USD 29 | Scheduled 29, settled portion 0. The next week shows one rescheduled and settled 29. The earlier receipt stays PLANNED. |
| test_t26_cash | Two open USD 600 alternatives in one dispute | Ordinary cash 0. A duplicate ruling leaves one USD 600 obligation. A distinct ruling leaves two totaling USD 1,200. |
| test_t21_backdate | Two days of waiting, USD 1 fee and USD 2 infrastructure | Known USD 3 before labor pricing. Approved 15 minutes at USD 40/hour add USD 10 once, bringing estimated cost to USD 13. |
| test_t28_loss | USD 200 verified error and USD 50 linked recovery | Net realized loss USD 150. No verified prevention from a hold. |
| test_t13_preview | One-year assumptions of USD 200,000 covered losses and 40% reduction | Gross USD 80,000 less USD 60,000 incremental cost gives USD 20,000 net. Uniform break-even is 30%. |
| test_t13_closures | USD 30 across four obligations | One verified payment and one verified rejection give USD 15 per verified closure. With unknown outcomes the unit cost is N/A. |
