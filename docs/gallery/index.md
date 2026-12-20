# Decision Receipt gallery

Offline runs · Synthetic actors and simulated payments. Official results score only the stated checks. Private details omitted.

## Official

| Case | Objective | Expectation | Observation | Mode | Result |
|---|---|---|---|---|---|
| [01 · INV-1001](case-01-original-offline-5138b6f530004261b45d2504c0e7c19c-8.md) | Inventory and integrity | inventory pass | WAIT_AP · STOCK_OK | Offline | PASS |
| [02 · 1002](case-02-original-offline-fd55a532d0594cd6b25ebcb8bd828cea-3.md) | Inventory and integrity | GadgetX requested 20, available 5 | PENDING_VERIFICATION · STOCK_SHORT | Offline | PASS |
| [03 · INV-1003](case-03-original-offline-5f670daa5e0d46429183137aa29ffcd4-3.md) | Inventory and integrity | FakeItem zero stock | PENDING_VERIFICATION · ZERO_STOCK | Offline | PASS |
| [04 · INV-1004](case-04-original-offline-8b8636de71c34d3aa8866e0bca8b3b51-8.md) | Inventory and integrity | inventory pass | WAIT_AP · STOCK_OK | Offline | PASS |
| [05 · INV-1004](case-05-original-offline-9fcdc0d095a14966bfa1f307b2be161a-8.md) | Inventory and integrity | inventory pass | WAIT_AP · STOCK_OK | Offline | PASS |
| [06 · INV-1005](case-06-original-offline-d7ca93bfd7cb4a78afefc662d8666c54-5.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_OK, STOCK_SHORT | Offline | UNSPECIFIED |
| [07 · INV-1006](case-07-original-offline-15a0a6535f0e436e8f4b23c38cbbba04-4.md) | Inventory and integrity | inventory pass | PENDING_VERIFICATION · STOCK_OK | Offline | PASS |
| [08 · INV-1007](case-08-original-offline-f37e18e4f2a94edf89b7a0fbac9be9c8-3.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_SHORT, STOCK_OK | Offline | UNSPECIFIED |
| [09 · INV-1008](case-09-original-offline-cc84cd259a86421ab55a31fea997bfdf-5.md) | Inventory and integrity | missing SuperGizmo and MegaSprocket | PENDING_VERIFICATION · ITEM_MISSING | Offline | PASS |
| [10 · INV-1009](case-10-original-offline-109dc9af0044496eb81a16c0773468ca-3.md) | Inventory and integrity | negative quantity before aggregation | PENDING_VERIFICATION · INVALID_QUANTITY, STOCK_OK | Offline | PASS |
| [11 · INV-1010](case-11-original-offline-6320f6351271478b81376a8d514071af-3.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_OK, ITEM_MISSING | Offline | UNSPECIFIED |
| [12 · INV-1011](case-12-original-offline-e0440a6a741d405bbf5d23aa2bb589b6-8.md) | Inventory and integrity | Unspecified | WAIT_AP · STOCK_OK | Offline | UNSPECIFIED |
| [13 · INV-1011](case-13-original-offline-29721f79706f4522a337e15a05c7d4c6-8.md) | Inventory and integrity | Unspecified | WAIT_AP · STOCK_OK | Offline | UNSPECIFIED |
| [14 · INV 1012](case-14-original-offline-a76f96dcdcf64efab8e6941a3fdaa834-3.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · ITEM_MISSING, STOCK_OK | Offline | UNSPECIFIED |
| [15 · INV 1012](case-15-original-offline-1d710960bdc747ea80784a80d5cd054c-3.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · ITEM_MISSING, STOCK_OK | Offline | UNSPECIFIED |
| [16 · INV-1013](case-16-original-offline-def124ccbe914287bf9cef4d21d48df5-5.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_SHORT | Offline | UNSPECIFIED |
| [17 · INV-1013](case-17-original-offline-49457429bab24544ab037538ac76b41f-5.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_SHORT | Offline | UNSPECIFIED |
| [18 · INV-1015](case-18-original-offline-f70980e3a8da42a38d8f6f768828dcd1-4.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_OK | Offline | UNSPECIFIED |
| [19 · INV-1016](case-19-original-offline-8c440057a72e4dfb9fcca4ee3cd09351-5.md) | Inventory and integrity | missing WidgetC | PENDING_VERIFICATION · STOCK_OK, ITEM_MISSING | Offline | PASS |

## Extended

| Case | Objective | Expectation | Observation | Mode | Result |
|---|---|---|---|---|---|
| [Synthetic · future plan](synthetic-correction-offline-a45fb4c715ca4a0fb1f40d2d51a3965f-15.md) | Missing zero | L3 AP then VP, PLANNED | PLANNED · STOCK_OK | Offline | PASS |
| [Synthetic · due](synthetic-correction-offline-a45fb4c715ca4a0fb1f40d2d51a3965f-17.md) | Missing zero | L3 AP then VP, PAID | PAID · STOCK_OK | Offline | PASS |
