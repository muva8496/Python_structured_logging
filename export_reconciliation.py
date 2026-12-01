import argparse
import logging
import os
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from dotenv import load_dotenv
from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from sqlalchemy import Connection, create_engine, text
from logger_setup import get_json_logger, log_structured

load_dotenv()


def build_engine_url() -> str:
    host = os.getenv("PG_HOST", "localhost")
    port = os.getenv("PG_PORT", "5432")
    db = os.getenv("PG_DB", "Quickmart_SQLAlchemy")
    user = os.getenv("PG_USER", "postgres")
    password = os.getenv("PG_PASSWORD", "")
    return f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{db}"


def _build_date_filter(
    column_name: str, start_date: date | None, end_date: date | None
) -> tuple[str, dict[str, Any]]:
    clauses: list[str] = []
    params: dict[str, Any] = {}
    if start_date is not None:
        clauses.append(f"{column_name} >= :start_date")
        params["start_date"] = start_date
    if end_date is not None:
        clauses.append(f"{column_name} <= :end_date")
        params["end_date"] = end_date
    if not clauses:
        return "", params
    return " AND " + " AND ".join(clauses), params


def build_summary_reconcile_sql(
    start_date: date | None, end_date: date | None
) -> tuple[Any, dict[str, Any]]:
    sales_filter, params = _build_date_filter("date", start_date, end_date)
    summary_filter, _ = _build_date_filter("sales_date", start_date, end_date)

    sql = text(
        f"""
        WITH sales_agg AS (
            SELECT
                date AS sales_date,
                branch_id,
                COUNT(*) AS transactions,
                COALESCE(SUM(quantity), 0)::bigint AS items_sold,
                COALESCE(SUM(gross_amount_kshs), 0)::numeric(16, 2) AS gross_kshs,
                COALESCE(SUM(discount_kshs), 0)::numeric(16, 2) AS discount_kshs,
                COALESCE(SUM(vat_kshs), 0)::numeric(16, 2) AS vat_kshs,
                COALESCE(SUM(net_sales_kshs), 0)::numeric(16, 2) AS net_sales_kshs,
                COALESCE(SUM(revenue_ex_vat_kshs), 0)::numeric(16, 2) AS revenue_ex_vat_kshs
            FROM public.sales
            WHERE date IS NOT NULL
              AND branch_id IS NOT NULL
              {sales_filter}
            GROUP BY date, branch_id
        ),
        summary_agg AS (
            SELECT
                sales_date,
                branch_id,
                COALESCE(transactions, 0)::bigint AS transactions,
                COALESCE(items_sold, 0)::bigint AS items_sold,
                COALESCE(gross_kshs, 0)::numeric(16, 2) AS gross_kshs,
                COALESCE(discount_kshs, 0)::numeric(16, 2) AS discount_kshs,
                COALESCE(vat_kshs, 0)::numeric(16, 2) AS vat_kshs,
                COALESCE(net_sales_kshs, 0)::numeric(16, 2) AS net_sales_kshs,
                COALESCE(revenue_ex_vat_kshs, 0)::numeric(16, 2) AS revenue_ex_vat_kshs
            FROM public.daily_branch_summary
            WHERE 1=1
              {summary_filter}
        ),
        joined AS (
            SELECT
                COALESCE(s.sales_date, d.sales_date) AS sales_date,
                COALESCE(s.branch_id, d.branch_id) AS branch_id,
                (d.branch_id IS NULL) AS missing_in_target,
                (s.branch_id IS NULL) AS extra_in_target,
                COALESCE(s.transactions, 0) AS source_transactions,
                COALESCE(d.transactions, 0) AS target_transactions,
                COALESCE(s.items_sold, 0) AS source_items_sold,
                COALESCE(d.items_sold, 0) AS target_items_sold,
                COALESCE(s.gross_kshs, 0) AS source_gross_kshs,
                COALESCE(d.gross_kshs, 0) AS target_gross_kshs,
                COALESCE(s.discount_kshs, 0) AS source_discount_kshs,
                COALESCE(d.discount_kshs, 0) AS target_discount_kshs,
                COALESCE(s.vat_kshs, 0) AS source_vat_kshs,
                COALESCE(d.vat_kshs, 0) AS target_vat_kshs,
                COALESCE(s.net_sales_kshs, 0) AS source_net_sales_kshs,
                COALESCE(d.net_sales_kshs, 0) AS target_net_sales_kshs,
                COALESCE(s.revenue_ex_vat_kshs, 0) AS source_revenue_ex_vat_kshs,
                COALESCE(d.revenue_ex_vat_kshs, 0) AS target_revenue_ex_vat_kshs
            FROM sales_agg s
            FULL OUTER JOIN summary_agg d
                ON s.sales_date = d.sales_date
               AND s.branch_id = d.branch_id
        )
        SELECT
            sales_date,
            branch_id,
            missing_in_target,
            extra_in_target,
            (source_transactions - target_transactions) AS txn_diff,
            (source_items_sold - target_items_sold) AS items_diff,
            (source_gross_kshs - target_gross_kshs) AS gross_diff_kshs,
            (source_discount_kshs - target_discount_kshs) AS discount_diff_kshs,
            (source_vat_kshs - target_vat_kshs) AS vat_diff_kshs,
            (source_net_sales_kshs - target_net_sales_kshs) AS net_sales_diff_kshs,
            (source_revenue_ex_vat_kshs - target_revenue_ex_vat_kshs) AS rev_ex_vat_diff_kshs,
            source_net_sales_kshs,
            target_net_sales_kshs
        FROM joined
        WHERE missing_in_target
           OR extra_in_target
           OR source_transactions <> target_transactions
           OR source_items_sold <> target_items_sold
           OR ABS(source_gross_kshs - target_gross_kshs) > 0.01
           OR ABS(source_discount_kshs - target_discount_kshs) > 0.01
           OR ABS(source_vat_kshs - target_vat_kshs) > 0.01
           OR ABS(source_net_sales_kshs - target_net_sales_kshs) > 0.01
           OR ABS(source_revenue_ex_vat_kshs - target_revenue_ex_vat_kshs) > 0.01
        ORDER BY sales_date DESC, branch_id ASC
        LIMIT :max_rows;
        """
    )
    return sql, params


def build_stream_reconcile_sql(
    start_date: date | None, end_date: date | None
) -> tuple[Any, dict[str, Any]]:
    sales_filter, params = _build_date_filter("date", start_date, end_date)
    stream_filter, _ = _build_date_filter("date", start_date, end_date)

    sql = text(
        f"""
        WITH sales_tx AS (
            SELECT
                transaction_id,
                date AS sales_date,
                branch_id,
                COALESCE(quantity, 0)::bigint AS items_sold,
                COALESCE(net_sales_kshs, 0)::numeric(16, 2) AS net_sales_kshs
            FROM public.sales
            WHERE transaction_id IS NOT NULL
              {sales_filter}
        ),
        stream_tx AS (
            SELECT
                transaction_id,
                date AS sales_date,
                branch_id,
                COALESCE(quantity, 0)::bigint AS items_sold,
                COALESCE(net_sales_kshs, 0)::numeric(16, 2) AS net_sales_kshs
            FROM public.sales_stream
            WHERE transaction_id IS NOT NULL
              {stream_filter}
        ),
        joined AS (
            SELECT
                COALESCE(s.sales_date, st.sales_date) AS sales_date,
                COALESCE(s.branch_id, st.branch_id) AS branch_id,
                COALESCE(s.transaction_id, st.transaction_id) AS transaction_id,
                (st.transaction_id IS NULL) AS missing_in_target,
                (s.transaction_id IS NULL) AS extra_in_target,
                COALESCE(s.items_sold, 0) AS source_items_sold,
                COALESCE(st.items_sold, 0) AS target_items_sold,
                COALESCE(s.net_sales_kshs, 0) AS source_net_sales_kshs,
                COALESCE(st.net_sales_kshs, 0) AS target_net_sales_kshs
            FROM sales_tx s
            FULL OUTER JOIN stream_tx st
                ON s.transaction_id = st.transaction_id
        )
        SELECT
            sales_date,
            branch_id,
            transaction_id,
            missing_in_target,
            extra_in_target,
            (source_items_sold - target_items_sold) AS items_diff,
            (source_net_sales_kshs - target_net_sales_kshs) AS net_sales_diff_kshs,
            source_net_sales_kshs,
            target_net_sales_kshs
        FROM joined
        WHERE missing_in_target
           OR extra_in_target
           OR source_items_sold <> target_items_sold
           OR ABS(source_net_sales_kshs - target_net_sales_kshs) > 0.01
        ORDER BY sales_date DESC, branch_id ASC, transaction_id ASC
        LIMIT :max_rows;
        """
    )
    return sql, params


def fetch_branch_payment_breakdown(
    conn: Connection,
    mode: str,
    start_date: date | None,
    end_date: date | None,
) -> list[dict[str, Any]]:
    """Aggregates mismatch metrics by branch_id and payment_method."""
    sales_filter, params = _build_date_filter("date", start_date, end_date)

    if mode == "stream":
        stream_filter, _ = _build_date_filter("date", start_date, end_date)
        sql = text(
            f"""
            WITH sales_tx AS (
                SELECT
                    transaction_id,
                    branch_id,
                    COALESCE(NULLIF(TRIM(payment_method), ''), 'UNKNOWN') AS payment_method,
                    COALESCE(quantity, 0)::bigint AS items_sold,
                    COALESCE(net_sales_kshs, 0)::numeric(16, 2) AS net_sales_kshs
                FROM public.sales
                WHERE transaction_id IS NOT NULL
                  {sales_filter}
            ),
            stream_tx AS (
                SELECT
                    transaction_id,
                    branch_id,
                    COALESCE(NULLIF(TRIM(payment_method), ''), 'UNKNOWN') AS payment_method,
                    COALESCE(quantity, 0)::bigint AS items_sold,
                    COALESCE(net_sales_kshs, 0)::numeric(16, 2) AS net_sales_kshs
                FROM public.sales_stream
                WHERE transaction_id IS NOT NULL
                  {stream_filter}
            ),
            mismatched_tx AS (
                SELECT
                    COALESCE(s.branch_id, st.branch_id, 'UNKNOWN') AS branch_id,
                    COALESCE(s.payment_method, st.payment_method, 'UNKNOWN') AS payment_method,
                    (st.transaction_id IS NULL)::int AS missing_in_stream_cnt,
                    (s.transaction_id IS NULL)::int AS extra_in_stream_cnt,
                    (COALESCE(s.items_sold, 0) - COALESCE(st.items_sold, 0)) AS items_diff,
                    (COALESCE(s.net_sales_kshs, 0) - COALESCE(st.net_sales_kshs, 0)) AS net_sales_diff_kshs,
                    COALESCE(s.net_sales_kshs, 0) AS sales_net_sales_kshs,
                    COALESCE(st.net_sales_kshs, 0) AS stream_net_sales_kshs
                FROM sales_tx s
                FULL OUTER JOIN stream_tx st
                    ON s.transaction_id = st.transaction_id
                WHERE st.transaction_id IS NULL
                   OR s.transaction_id IS NULL
                   OR COALESCE(s.items_sold, 0) <> COALESCE(st.items_sold, 0)
                   OR ABS(COALESCE(s.net_sales_kshs, 0) - COALESCE(st.net_sales_kshs, 0)) > 0.01
            )
            SELECT
                branch_id,
                payment_method,
                COUNT(*) AS mismatched_tx_count,
                SUM(missing_in_stream_cnt) AS missing_in_stream_count,
                SUM(extra_in_stream_cnt) AS extra_in_stream_count,
                SUM(items_diff) AS total_items_diff,
                SUM(net_sales_diff_kshs)::numeric(16, 2) AS total_net_sales_diff_kshs,
                SUM(sales_net_sales_kshs)::numeric(16, 2) AS sales_net_sales_kshs,
                SUM(stream_net_sales_kshs)::numeric(16, 2) AS stream_net_sales_kshs
            FROM mismatched_tx
            GROUP BY branch_id, payment_method
            ORDER BY ABS(SUM(net_sales_diff_kshs)) DESC, branch_id ASC, payment_method ASC;
            """
        )
    else:
        summary_filter, _ = _build_date_filter("sales_date", start_date, end_date)
        sql = text(
            f"""
            WITH sales_agg AS (
                SELECT
                    date AS sales_date,
                    branch_id,
                    COUNT(*) AS transactions,
                    COALESCE(SUM(quantity), 0)::bigint AS items_sold,
                    COALESCE(SUM(net_sales_kshs), 0)::numeric(16, 2) AS net_sales_kshs
                FROM public.sales
                WHERE date IS NOT NULL
                  AND branch_id IS NOT NULL
                  {sales_filter}
                GROUP BY date, branch_id
            ),
            summary_agg AS (
                SELECT
                    sales_date,
                    branch_id,
                    COALESCE(transactions, 0)::bigint AS transactions,
                    COALESCE(items_sold, 0)::bigint AS items_sold,
                    COALESCE(net_sales_kshs, 0)::numeric(16, 2) AS net_sales_kshs
                FROM public.daily_branch_summary
                WHERE 1=1
                  {summary_filter}
            ),
            mismatched_keys AS (
                SELECT
                    COALESCE(s.sales_date, d.sales_date) AS sales_date,
                    COALESCE(s.branch_id, d.branch_id) AS branch_id
                FROM sales_agg s
                FULL OUTER JOIN summary_agg d
                    ON s.sales_date = d.sales_date
                   AND s.branch_id = d.branch_id
                WHERE d.branch_id IS NULL
                   OR s.branch_id IS NULL
                   OR s.transactions <> d.transactions
                   OR s.items_sold <> d.items_sold
                   OR ABS(s.net_sales_kshs - d.net_sales_kshs) > 0.01
            )
            SELECT
                mk.branch_id,
                COALESCE(NULLIF(TRIM(s.payment_method), ''), 'SUMMARY_ONLY_NO_SALES_ROWS') AS payment_method,
                COUNT(DISTINCT mk.sales_date) AS affected_days,
                COUNT(s.transaction_id) AS sales_tx_count,
                COALESCE(SUM(s.quantity), 0)::bigint AS sales_items_sold,
                COALESCE(SUM(s.net_sales_kshs), 0)::numeric(16, 2) AS sales_net_sales_kshs
            FROM mismatched_keys mk
            LEFT JOIN public.sales s
                ON s.date = mk.sales_date
               AND s.branch_id = mk.branch_id
            GROUP BY mk.branch_id, COALESCE(NULLIF(TRIM(s.payment_method), ''), 'SUMMARY_ONLY_NO_SALES_ROWS')
            ORDER BY sales_net_sales_kshs DESC, mk.branch_id ASC, payment_method ASC;
            """
        )

    rows = conn.execute(sql, params).mappings().all()
    return [dict(r) for r in rows]


def _append_table_sheet(ws, rows: list[dict[str, Any]], empty_message: str) -> None:
    if rows:
        headers = list(rows[0].keys())
        ws.append(headers)
        for row in rows:
            ws.append(
                [
                    str(v) if isinstance(v, date) else v
                    for v in (row.get(h) for h in headers)
                ]
            )
    else:
        ws.append(["Status"])
        ws.append([empty_message])


def write_reconciliation_xlsx(
    rows: list[dict[str, Any]],
    breakdown_rows: list[dict[str, Any]],
    output_path: Path,
    mode: str,
    start_date: date | None,
    end_date: date | None,
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()

    summary_ws = wb.active
    summary_ws.title = "Overview"

    total_net_sales_diff = round(
        sum(float(r.get("net_sales_diff_kshs") or 0.0) for r in rows), 2
    )
    total_items_diff = sum(int(r.get("items_diff") or 0) for r in rows)

    summary_rows = [
        ("Generated At (UTC)", datetime.now(timezone.utc).isoformat()),
        ("Mode", mode),
        ("Start Date", str(start_date) if start_date else "ALL"),
        ("End Date", str(end_date) if end_date else "ALL"),
        ("Mismatch Rows Exported", len(rows)),
        ("Branch x Payment Groups", len(breakdown_rows)),
        ("Total Items Diff", total_items_diff),
        ("Total Net Sales Diff (KSHS)", total_net_sales_diff),
    ]
    summary_ws.append(["Metric", "Value"])
    for metric, val in summary_rows:
        summary_ws.append([metric, val])

    detail_ws = wb.create_sheet(title="Mismatches")
    _append_table_sheet(detail_ws, rows, "No mismatches found for the selected filter.")

    breakdown_ws = wb.create_sheet(title="Branch & Payment Breakdown")
    _append_table_sheet(
        breakdown_ws,
        breakdown_rows,
        "No branch/payment breakdown rows for the selected filter.",
    )

    for ws in (summary_ws, detail_ws, breakdown_ws):
        ws.freeze_panes = "A2"
        for col_idx in range(1, ws.max_column + 1):
            col_letter = get_column_letter(col_idx)
            max_len = max(
                (
                    len(str(ws.cell(row=r, column=col_idx).value or ""))
                    for r in range(1, ws.max_row + 1)
                ),
                default=10,
            )
            ws.column_dimensions[col_letter].width = min(max_len + 4, 45)

    wb.save(output_path)


def inspect_and_export(
    mode: str = "summary",
    start_date: date | None = None,
    end_date: date | None = None,
    max_rows: int = 500,
    output_file: str = "exports/reconciliation_report.xlsx",
) -> None:
    logger = get_json_logger(
        name="qm_reconcile_export",
        log_file=os.getenv("LOG_FILE", "logs/qm_sqlalchemy.jsonl"),
    )
    engine = create_engine(build_engine_url(), pool_pre_ping=True)
    out_path = Path(output_file)

    log_structured(
        logger,
        logging.INFO,
        "Starting reconciliation inspection and XLSX export",
        mode=mode,
        start_date=str(start_date) if start_date else None,
        end_date=str(end_date) if end_date else None,
        output_file=str(out_path),
    )

    try:
        if mode == "summary":
            sql, params = build_summary_reconcile_sql(start_date, end_date)
        elif mode == "stream":
            sql, params = build_stream_reconcile_sql(start_date, end_date)
        else:
            raise ValueError(f"Unsupported mode: {mode}")

        params["max_rows"] = max_rows

        with engine.connect() as conn:
            result = conn.execute(sql, params).mappings().all()
            breakdown_rows = fetch_branch_payment_breakdown(
                conn=conn,
                mode=mode,
                start_date=start_date,
                end_date=end_date,
            )

        rows = [dict(r) for r in result]
        total_net_sales_diff = round(
            sum(float(r.get("net_sales_diff_kshs") or 0.0) for r in rows), 2
        )

        print(
            f"Mode: {mode} | Mismatches: {len(rows)} | "
            f"Branch x Payment groups: {len(breakdown_rows)} | "
            f"Total net_sales_diff_kshs: {total_net_sales_diff}"
        )
        for sample in breakdown_rows[:5]:
            print("  Breakdown sample:", sample)

        write_reconciliation_xlsx(
            rows=rows,
            breakdown_rows=breakdown_rows,
            output_path=out_path,
            mode=mode,
            start_date=start_date,
            end_date=end_date,
        )

        log_structured(
            logger,
            logging.INFO,
            "Exported reconciliation findings to XLSX",
            mode=mode,
            mismatch_count=len(rows),
            breakdown_group_count=len(breakdown_rows),
            total_net_sales_diff_kshs=total_net_sales_diff,
            output_file=str(out_path.resolve()),
        )
    except Exception as exc:
        log_structured(
            logger,
            logging.ERROR,
            "Reconciliation inspection or XLSX export failed",
            exc_info=exc,
            mode=mode,
            output_file=str(out_path),
        )
        raise


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Inspect reconciliation mismatches and export to XLSX."
    )
    parser.add_argument("--mode", choices=["summary", "stream"], default="summary")
    parser.add_argument("--start-date", type=date.fromisoformat, default=None)
    parser.add_argument("--end-date", type=date.fromisoformat, default=None)
    parser.add_argument("--max-rows", type=int, default=500)
    parser.add_argument(
        "--output",
        default="exports/reconciliation_report.xlsx",
        help="Target .xlsx path.",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    inspect_and_export(
        mode=args.mode,
        start_date=args.start_date,
        end_date=args.end_date,
        max_rows=args.max_rows,
        output_file=args.output,
    )