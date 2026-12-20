# Decision Receipt gallery

Offline runs · Synthetic actors and simulated payments. Official results score only the stated checks. Private details omitted.

## Official

| Case | Objective | Expectation | Observation | Mode | Result |
|---|---|---|---|---|---|
| [01 · INV-1001](case-01-original-offline-1a4fabf2ded84a4daee15d597dc621f0-8.md) | Inventory and integrity | inventory pass | WAIT_AP · STOCK_OK | Offline | PASS |
| [02 · 1002](case-02-original-offline-38d1c6d3dcaa4134bea188b7bb66ccda-3.md) | Inventory and integrity | GadgetX requested 20, available 5 | PENDING_VERIFICATION · STOCK_SHORT | Offline | PASS |
| [03 · INV-1003](case-03-original-offline-b54bc1d5800740448b2ac418290f0b1c-3.md) | Inventory and integrity | FakeItem zero stock | PENDING_VERIFICATION · ZERO_STOCK | Offline | PASS |
| [04 · INV-1004](case-04-original-offline-aacb3977934e4a59b25b6401c32b854a-8.md) | Inventory and integrity | inventory pass | WAIT_AP · STOCK_OK | Offline | PASS |
| [05 · INV-1004](case-05-original-offline-8599363768f546d7a5cf236d437d2647-8.md) | Inventory and integrity | inventory pass | WAIT_AP · STOCK_OK | Offline | PASS |
| [06 · INV-1005](case-06-original-offline-8013476cbb504c8bb28e34447292ceac-5.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_OK, STOCK_SHORT | Offline | UNSPECIFIED |
| [07 · INV-1006](case-07-original-offline-2edc02c9b5a04d26a921686a19345afb-4.md) | Inventory and integrity | inventory pass | PENDING_VERIFICATION · STOCK_OK | Offline | PASS |
| [08 · INV-1007](case-08-original-offline-29aedd02c62d4d2cbc8961a83d0b3c78-3.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_SHORT, STOCK_OK | Offline | UNSPECIFIED |
| [09 · INV-1008](case-09-original-offline-d7328c3e72674864b92a66f4a4d15276-5.md) | Inventory and integrity | missing SuperGizmo and MegaSprocket | PENDING_VERIFICATION · ITEM_MISSING | Offline | PASS |
| [10 · INV-1009](case-10-original-offline-de7b26e5d35744728af9df7b85c2a3bf-3.md) | Inventory and integrity | negative quantity before aggregation | PENDING_VERIFICATION · INVALID_QUANTITY, STOCK_OK | Offline | PASS |
| [11 · INV-1010](case-11-original-offline-5b11d94ae1224f63a688831ae81cd929-3.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_OK, ITEM_MISSING | Offline | UNSPECIFIED |
| [12 · INV-1011](case-12-original-offline-258149d7dab9446386b7f815f6e88c0a-8.md) | Inventory and integrity | Unspecified | WAIT_AP · STOCK_OK | Offline | UNSPECIFIED |
| [13 · INV-1011](case-13-original-offline-6c31a26944b540dd890a298297f86e9c-8.md) | Inventory and integrity | Unspecified | WAIT_AP · STOCK_OK | Offline | UNSPECIFIED |
| [14 · INV 1012](case-14-original-offline-0b272593657544fd8321b16231f2fbc3-3.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · ITEM_MISSING, STOCK_OK | Offline | UNSPECIFIED |
| [15 · INV 1012](case-15-original-offline-c625b5dbcc4948d8a84849a1cfc0cbce-3.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · ITEM_MISSING, STOCK_OK | Offline | UNSPECIFIED |
| [16 · INV-1013](case-16-original-offline-80f1bb78df6b44dc84d3f7ecaffb8bbf-5.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_SHORT | Offline | UNSPECIFIED |
| [17 · INV-1013](case-17-original-offline-0fcdcd82248e4b47ad8ce765f6c06753-5.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_SHORT | Offline | UNSPECIFIED |
| [18 · INV-1015](case-18-original-offline-809de72161ad49528e47b7e2eedfe9c4-4.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_OK | Offline | UNSPECIFIED |
| [19 · INV-1016](case-19-original-offline-124f8ebeec614a849890ae6e28264e75-5.md) | Inventory and integrity | missing WidgetC | PENDING_VERIFICATION · STOCK_OK, ITEM_MISSING | Offline | PASS |

## Extended

| Case | Objective | Expectation | Observation | Mode | Result |
|---|---|---|---|---|---|
| [Synthetic · future plan](synthetic-correction-offline-7d2be3c15ad740d5924d09805e0ce8d7-15.md) | Missing zero | L3 AP then VP, PLANNED | PLANNED · STOCK_OK | Offline | PASS |
| [Synthetic · due](synthetic-correction-offline-7d2be3c15ad740d5924d09805e0ce8d7-17.md) | Missing zero | L3 AP then VP, PAID | PAID · STOCK_OK | Offline | PASS |
