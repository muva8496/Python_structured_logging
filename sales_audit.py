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


def run_sales_audit() -> None:
    logger = get_json_logger(
        name="qm_sales_audit",
        log_file=os.getenv("LOG_FILE", "logs/qm_sqlalchemy.jsonl"),
    )
    engine = create_engine(build_engine_url(), pool_pre_ping=True)

    log_structured(logger, logging.INFO, "Starting sales table audit", table="sales")

    try:
        with engine.connect() as conn:
            summary = conn.execute(
                text(
                    """
                    SELECT
                        COUNT(*) AS total_rows,
                        COUNT(*) FILTER (WHERE branch_id IS NULL OR net_sales_kshs IS NULL) AS null_key_rows,
                        COUNT(*) FILTER (WHERE quantity <= 0 OR net_sales_kshs < 0) AS non_positive_rows,
                        COALESCE(SUM(net_sales_kshs), 0) AS total_net_sales_kshs
                    FROM public.sales;
                    """
                )
            ).mappings().one()

            log_structured(
                logger,
                logging.INFO,
                "Sales table summary metrics computed",
                table="sales",
                total_rows=int(summary["total_rows"]),
                null_key_rows=int(summary["null_key_rows"]),
                non_positive_rows=int(summary["non_positive_rows"]),
                total_net_sales_kshs=float(summary["total_net_sales_kshs"]),
            )

            if summary["null_key_rows"] > 0 or summary["non_positive_rows"] > 0:
                log_structured(
                    logger,
                    logging.WARNING,
                    "Data quality anomalies detected in sales",
                    table="sales",
                    null_key_rows=int(summary["null_key_rows"]),
                    non_positive_rows=int(summary["non_positive_rows"]),
                )
    except Exception as exc:
        log_structured(
            logger,
            logging.ERROR,
            "Sales audit query failed",
            exc_info=exc,
            table="sales",
        )
        raise


if __name__ == "__main__":
    run_sales_audit()