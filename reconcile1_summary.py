import argparse
import logging
import os
from datetime import date
from typing import Any
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from logger_setup import get_json_logger, log_structured

load_dotenv()


def build_engine_url() -> str:
    host = os.getenv("PG_HOST", "localhost")
    port = os.getenv("PG_PORT", "5432")
    db = os.getenv("PG_DB", "Quickmart_SQLAlchemy")
    user = os.getenv("PG_USER", "postgres")
    password = os.getenv("PG_PASSWORD", "")
    return f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{db}"


def _build_date_filter(column_name: str, start_date: date | None, end_date: date | None) -> tuple[str, dict[str, Any]]:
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


def build_summary_reconcile_sql(start_date: date | None, end_date: date | None) -> tuple[Any, dict[str, Any]]:
    sales_filter, params = _build_date_filter("date", start_date, end_date)
    summary_filter, _ = _build_date_filter("sales_date", start_date, end_date)
    params["max_rows"] = 200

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


def build_stream_reconcile_sql(start_date: date | None, end_date: date | None) -> tuple[Any, dict[str, Any]]:
    sales_filter, params = _build_date_filter("date", start_date, end_date)
    stream_filter, _ = _build_date_filter("date", start_date, end_date)
    params["max_rows"] = 200

    sql = text(
        f"""
        WITH sales_tx AS (
            SELECT
                transaction_id,
                date AS sales_date,
                branch_id,
                COALESCE(quantity, 0)::bigint AS items_sold,
                COALESCE(gross_amount_kshs, 0)::numeric(16, 2) AS gross_kshs,
                COALESCE(discount_kshs, 0)::numeric(16, 2) AS discount_kshs,
                COALESCE(vat_kshs, 0)::numeric(16, 2) AS vat_kshs,
                COALESCE(net_sales_kshs, 0)::numeric(16, 2) AS net_sales_kshs,
                COALESCE(revenue_ex_vat_kshs, 0)::numeric(16, 2) AS revenue_ex_vat_kshs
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
                COALESCE(gross_amount_kshs, 0)::numeric(16, 2) AS gross_kshs,
                COALESCE(discount_kshs, 0)::numeric(16, 2) AS discount_kshs,
                COALESCE(vat_kshs, 0)::numeric(16, 2) AS vat_kshs,
                COALESCE(net_sales_kshs, 0)::numeric(16, 2) AS net_sales_kshs,
                COALESCE(revenue_ex_vat_kshs, 0)::numeric(16, 2) AS revenue_ex_vat_kshs
            FROM public.sales_stream
            WHERE transaction_id IS NOT NULL
              {stream_filter}
        ),
        joined AS (
            SELECT
                COALESCE(s.sales_date, st.sales_date) AS sales_date,
                COALESCE(s.branch_id, st.branch_id) AS branch_id,
                COALESCE(s.transaction_id, st.transaction_id) AS transaction_id,
                (st.transaction_id IS NULL) AS missing_in_stream,
                (s.transaction_id IS NULL) AS extra_in_stream,
                COALESCE(s.items_sold, 0) AS sales_items_sold,
                COALESCE(st.items_sold, 0) AS stream_items_sold,
                COALESCE(s.net_sales_kshs, 0) AS sales_net_sales_kshs,
                COALESCE(st.net_sales_kshs, 0) AS stream_net_sales_kshs
            FROM sales_tx s
            FULL OUTER JOIN stream_tx st
                ON s.transaction_id = st.transaction_id
        )
        SELECT
            sales_date,
            branch_id,
            transaction_id,
            missing_in_stream,
            extra_in_stream,
            (sales_items_sold - stream_items_sold) AS items_diff,
            (sales_net_sales_kshs - stream_net_sales_kshs) AS net_sales_diff_kshs,
            sales_net_sales_kshs,
            stream_net_sales_kshs
        FROM joined
        WHERE missing_in_stream
           OR extra_in_stream
           OR sales_items_sold <> stream_items_sold
           OR ABS(sales_net_sales_kshs - stream_net_sales_kshs) > 0.01
        ORDER BY sales_date DESC, branch_id ASC, transaction_id ASC
        LIMIT :max_rows;
        """
    )
    return sql, params


def run_reconciliation(
    mode: str = "summary",
    start_date: date | None = None,
    end_date: date | None = None,
    max_rows: int = 200,
) -> None:
    logger = get_json_logger(
        name="qm_reconcile",
        log_file=os.getenv("LOG_FILE", "logs/qm_sqlalchemy.jsonl"),
    )
    engine = create_engine(build_engine_url(), pool_pre_ping=True)

    target_table = "public.daily_branch_summary" if mode == "summary" else "public.sales_stream"

    log_structured(
        logger,
        logging.INFO,
        "Starting reconciliation run",
        mode=mode,
        source_table="public.sales",
        target_table=target_table,
        start_date=str(start_date) if start_date else None,
        end_date=str(end_date) if end_date else None,
        max_rows=max_rows,
    )

    try:
        if mode == "summary":
            sql, params = build_summary_reconcile_sql(start_date, end_date)
        elif mode == "stream":
            sql, params = build_stream_reconcile_sql(start_date, end_date)
        else:
            raise ValueError(f"Unsupported reconciliation mode: {mode}")

        params["max_rows"] = max_rows

        with engine.connect() as conn:
            mismatches = conn.execute(sql, params).mappings().all()

        for row in mismatches:
            if mode == "summary":
                if row["missing_in_target"]:
                    reason = "missing_in_summary"
                elif row["extra_in_target"]:
                    reason = "extra_in_summary"
                else:
                    reason = "metric_mismatch"

                log_structured(
                    logger,
                    logging.WARNING,
                    "Summary reconciliation mismatch detected",
                    mode=mode,
                    reason=reason,
                    sales_date=str(row["sales_date"]),
                    branch_id=row["branch_id"],
                    txn_diff=int(row["txn_diff"]),
                    items_diff=int(row["items_diff"]),
                    gross_diff_kshs=float(row["gross_diff_kshs"]),
                    discount_diff_kshs=float(row["discount_diff_kshs"]),
                    vat_diff_kshs=float(row["vat_diff_kshs"]),
                    net_sales_diff_kshs=float(row["net_sales_diff_kshs"]),
                    rev_ex_vat_diff_kshs=float(row["rev_ex_vat_diff_kshs"]),
                    sales_net_sales_kshs=float(row["source_net_sales_kshs"]),
                    summary_net_sales_kshs=float(row["target_net_sales_kshs"]),
                )
            else:
                if row["missing_in_stream"]:
                    reason = "missing_in_stream"
                elif row["extra_in_stream"]:
                    reason = "extra_in_stream"
                else:
                    reason = "transaction_metric_mismatch"

                log_structured(
                    logger,
                    logging.WARNING,
                    "Stream reconciliation mismatch detected",
                    mode=mode,
                    reason=reason,
                    sales_date=str(row["sales_date"]),
                    branch_id=row["branch_id"],
                    transaction_id=row["transaction_id"],
                    items_diff=int(row["items_diff"]),
                    net_sales_diff_kshs=float(row["net_sales_diff_kshs"]),
                    sales_net_sales_kshs=float(row["sales_net_sales_kshs"]),
                    stream_net_sales_kshs=float(row["stream_net_sales_kshs"]),
                )

        log_structured(
            logger,
            logging.INFO,
            "Reconciliation completed",
            mode=mode,
            mismatch_count=len(mismatches),
            capped_at_limit=len(mismatches) == max_rows,
            start_date=str(start_date) if start_date else None,
            end_date=str(end_date) if end_date else None,
        )
    except Exception as exc:
        log_structured(
            logger,
            logging.ERROR,
            "Reconciliation query failed",
            exc_info=exc,
            mode=mode,
        )
        raise


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Reconcile public.sales against summary or stream tables.")
    parser.add_argument(
        "--mode",
        choices=["summary", "stream"],
        default="summary",
        help="Compare sales against daily_branch_summary ('summary') or sales_stream ('stream').",
    )
    parser.add_argument(
        "--start-date",
        type=date.fromisoformat,
        default=None,
        help="Inclusive start date (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--end-date",
        type=date.fromisoformat,
        default=None,
        help="Inclusive end date (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--max-rows",
        type=int,
        default=200,
        help="Maximum mismatch rows to emit per run.",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    run_reconciliation(
        mode=args.mode,
        start_date=args.start_date,
        end_date=args.end_date,
        max_rows=args.max_rows,
    )