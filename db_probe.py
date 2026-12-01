import logging
import os
from dotenv import load_dotenv
from sqlalchemy import create_engine, inspect, text
from logger_setup import get_json_logger, log_structured

load_dotenv()


def build_engine_url() -> str:
    host = os.getenv("PG_HOST", "localhost")
    port = os.getenv("PG_PORT", "5432")
    db = os.getenv("PG_DB", "QM_SQLAlchemy")
    user = os.getenv("PG_USER", "postgres")
    password = os.getenv("PG_PASSWORD", "")
    return f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{db}"


def run_probe() -> None:
    logger = get_json_logger(
        name="qm_db_probe",
        log_file=os.getenv("LOG_FILE", "logs/qm_sqlalchemy.jsonl"),
    )

    url = build_engine_url()
    log_structured(
        logger,
        logging.INFO,
        "Connecting to PostgreSQL database",
        database=os.getenv("PG_DB", "QM_SQLAlchemy"),
        host=os.getenv("PG_HOST", "localhost"),
    )

    try:
        engine = create_engine(url, pool_pre_ping=True)
        with engine.connect() as conn:
            version = conn.execute(text("SELECT version();")).scalar_one()
            tables = inspect(engine).get_table_names(schema="public")

        log_structured(
            logger,
            logging.INFO,
            "Database connection verified",
            table_count=len(tables),
            tables=tables,
            pg_version=version.split(",")[0],
        )
    except Exception as exc:
        log_structured(
            logger,
            logging.ERROR,
            "Database connection or inspection failed",
            exc_info=exc,
            database=os.getenv("PG_DB", "QM_SQLAlchemy"),
        )
        raise


if __name__ == "__main__":
    run_probe()