# Implementation notes

## S01 assumptions

* F01, F02 and F03 use `demo-config-v1`. An explicit workspace names the durable root for demo or pilot and a parent for newly allocated scenario or evaluation runs. This preserves isolation across repeated evaluation commands. Defaults sit under `.acme-local/`, with persistent demo at `.acme-local/demo/`. The host civil date is the system default. A frozen clock can supply an independent logical date. See `test_t01_settings`, `test_t01_concurrent_roots` and `test_t01_profiles`.
* F01 and F31 pin `demo-policy-v1` for USD. L1 includes 1 through 100000 cents. L2 includes 100001 through 1000000 cents. Higher amounts have an L3 floor. These example thresholds grant no approval or dispatch rights. See `test_t01_floor`.
* F01 and F06 return a structured, non-retryable configuration error until the selected workflow exists. No business history is created by that error. See `test_t01_unsupported`.
* F76 uses paths relative to the manifest root. The local revision is unknown. SHA-256 covers original bytes. ASCII text is recorded as UTF-8 compatible. The abbreviated 1002 request matches the F76 example by item and quantity. The unchanged INV-1004 revision also fits the F13 stock limits. Its authority remains unresolved. Repeated representations remain independent files. Expectations are evaluation-only. See `test_t02_coverage` and `test_t02_paths`.
* F78 allows a runner to place disposable reports inside its checkout because the temporary directory can itself be local. Use a fresh path. Existing in-tree files require an XML suffix and either an empty file or a testsuites root. See `test_t01_report_destination`.

For F78, implicit reports use disposable storage outside the checkout when the supplied temporary directory is inside it. A host can explicitly request a fresh XML path in a runner directory. The gate refuses aliases or existing private output there and still blocks Git metadata, installed dependencies, credentials and original inputs. See `test_t01_runner_xml`.

F78 assumes the host provisions its own output directory before requesting a nested JUnit path. The gate accepts fresh direct XML paths there without relying on one directory name or depth. It refuses known Git storage directories, new top-level entries, aliases and existing private files. Local runs use disposable storage. See `test_t01_nested_host_report`.
