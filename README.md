# Quickmart SQLAlchemy Structured Logging & Reconciliation

A local Python, SQLAlchemy, `psycopg2`, and `openpyxl` toolkit for structured JSON logging, data quality auditing, and cross-table ledger reconciliation against the `Quickmart_SQLAlchemy` database on PostgreSQL 18.6. Developed and run inside VS Code using a Conda environment (`pq_env`) in Anaconda Prompt on Windows, the project focuses on fast, deterministic local execution, modular scripts, and machine-readable telemetry.

---

## Architecture & Modules

* **Structured JSON Logging (`logger_setup.py`)**
  * Formats log records as single-line JSON (`jsonl`) objects with UTC timestamps, log levels, module and line numbers, structured context payloads, and full exception tracebacks.
  * Routes logs simultaneously to `stdout` and a persistent log file (`logs/qm_sqlalchemy.jsonl`).
  * Installs a global `sys.excepthook` handler to capture uncaught runtime exceptions before process exit.
* **Database Connectivity & Sales Audit (`db_probe.py`, `sales_audit.py`)**
  * Verifies PostgreSQL engine connectivity, server version, and tables in the `public` schema (`branches`, `sales`, `daily_branch_summary`, `sales_stream`, `rejected_sales`, and related tables).
  * Audits `public.sales` for null keys (`branch_id`, `net_sales_kshs`), non-positive quantities or negative net sales, and aggregate net sales totals.
* **Summary & Stream Reconciliation (`reconcile_summary.py`)**
  * Supports `--mode summary` (reconciling `public.sales` aggregated by `date` and `branch_id` against `public.daily_branch_summary`) and `--mode stream` (reconciling `public.sales` against `public.sales_stream` at the `transaction_id` level).
  * Supports optional `--start-date` and `--end-date` filters (`YYYY-MM-DD`) and `--max-rows` limits, emitting structured JSON `WARNING` events per mismatch and a completion `INFO` summary.
* **XLSX Inspection & Export (`export_reconciliation.py`)**
  * Prints mismatch counts, total `net_sales_diff_kshs`, and sample records to the terminal.
  * Generates multi-sheet `.xlsx` workbooks (`Overview`, `Mismatches`, and `Branch & Payment Breakdown`) with frozen header rows and auto-adjusted column widths.

---

## Project Structure

```text
Python_structured_logging/
├── .env                          # Local DB & log configuration (ignored by Git)
├── .gitignore                    # Excludes secrets, logs, exports, and cache files
├── logger_setup.py               # JSONL formatter, dual handlers, exception hook
├── db_probe.py                   # Connection check & public schema table discovery
├── sales_audit.py                # Sales table quality checks & anomaly logging
├── reconcile_summary.py          # Summary and stream reconciliation engine
├── export_reconciliation.py      # Terminal inspection & multi-sheet XLSX exporter
├── logs/
│   └── qm_sqlalchemy.jsonl       # Runtime structured JSON logs (ignored by Git)
└── exports/                      # Generated XLSX reconciliation reports (ignored by Git)"# Python_structured_logging" 
