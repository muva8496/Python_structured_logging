import logging
import os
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


RECONCILE_SQL = text(
    """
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
    ),
    joined AS (
        SELECT
            COALESCE(s.sales_date, d.sales_date) AS sales_date,
            COALESCE(s.branch_id, d.branch_id) AS branch_id,
            (d.branch_id IS NULL) AS missing_in_summary,
            (s.branch_id IS NULL) AS extra_in_summary,
            COALESCE(s.transactions, 0) AS sales_transactions,
            COALESCE(d.transactions, 0) AS summary_transactions,
            COALESCE(s.items_sold, 0) AS sales_items_sold,
            COALESCE(d.items_sold, 0) AS summary_items_sold,
            COALESCE(s.gross_kshs, 0) AS sales_gross_kshs,
            COALESCE(d.gross_kshs, 0) AS summary_gross_kshs,
            COALESCE(s.discount_kshs, 0) AS sales_discount_kshs,
            COALESCE(d.discount_kshs, 0) AS summary_discount_kshs,
            COALESCE(s.vat_kshs, 0) AS sales_vat_kshs,
            COALESCE(d.vat_kshs, 0) AS summary_vat_kshs,
            COALESCE(s.net_sales_kshs, 0) AS sales_net_sales_kshs,
            COALESCE(d.net_sales_kshs, 0) AS summary_net_sales_kshs,
            COALESCE(s.revenue_ex_vat_kshs, 0) AS sales_revenue_ex_vat_kshs,
            COALESCE(d.revenue_ex_vat_kshs, 0) AS summary_revenue_ex_vat_kshs
        FROM sales_agg s
        FULL OUTER JOIN summary_agg d
            ON s.sales_date = d.sales_date
           AND s.branch_id = d.branch_id
    )
    SELECT
        sales_date,
        branch_id,
        missing_in_summary,
        extra_in_summary,
        (sales_transactions - summary_transactions) AS txn_diff,
        (sales_items_sold - summary_items_sold) AS items_diff,
        (sales_gross_kshs - summary_gross_kshs) AS gross_diff_kshs,
        (sales_discount_kshs - summary_discount_kshs) AS discount_diff_kshs,
        (sales_vat_kshs - summary_vat_kshs) AS vat_diff_kshs,
        (sales_net_sales_kshs - summary_net_sales_kshs) AS net_sales_diff_kshs,
        (sales_revenue_ex_vat_kshs - summary_revenue_ex_vat_kshs) AS rev_ex_vat_diff_kshs,
        sales_net_sales_kshs,
        summary_net_sales_kshs
    FROM joined
    WHERE missing_in_summary
       OR extra_in_summary
       OR sales_transactions <> summary_transactions
       OR sales_items_sold <> summary_items_sold
       OR ABS(sales_gross_kshs - summary_gross_kshs) > 0.01
       OR ABS(sales_discount_kshs - summary_discount_kshs) > 0.01
       OR ABS(sales_vat_kshs - summary_vat_kshs) > 0.01
       OR ABS(sales_net_sales_kshs - summary_net_sales_kshs) > 0.01
       OR ABS(sales_revenue_ex_vat_kshs - summary_revenue_ex_vat_kshs) > 0.01
    ORDER BY sales_date DESC, branch_id ASC
    LIMIT :max_rows;
    """
)


def run_reconciliation(max_rows: int = 200) -> None:
    logger = get_json_logger(
        name="qm_summary_reconcile",
        log_file=os.getenv("LOG_FILE", "logs/qm_sqlalchemy.jsonl"),
    )
    engine = create_engine(build_engine_url(), pool_pre_ping=True)

    log_structured(
        logger,
        logging.INFO,
        "Starting reconciliation between sales and daily_branch_summary",
        source_table="public.sales",
        target_table="public.daily_branch_summary",
        max_rows=max_rows,
    )

    try:
        with engine.connect() as conn:
            mismatches = conn.execute(RECONCILE_SQL, {"max_rows": max_rows}).mappings().all()

        for row in mismatches:
            if row["missing_in_summary"]:
                reason = "missing_in_summary"
            elif row["extra_in_summary"]:
                reason = "extra_in_summary"
            else:
                reason = "metric_mismatch"

            log_structured(
                logger,
                logging.WARNING,
                "Reconciliation mismatch detected",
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
                sales_net_sales_kshs=float(row["sales_net_sales_kshs"]),
                summary_net_sales_kshs=float(row["summary_net_sales_kshs"]),
            )

        log_structured(
            logger,
            logging.INFO,
            "Reconciliation completed",
            mismatch_count=len(mismatches),
            capped_at_limit=len(mismatches) == max_rows,
        )
    except Exception as exc:
        log_structured(
            logger,
            logging.ERROR,
            "Reconciliation query failed",
            exc_info=exc,
        )
        raise


if __name__ == "__main__":
    run_reconciliation()