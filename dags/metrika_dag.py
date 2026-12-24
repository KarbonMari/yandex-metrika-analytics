"""Локальная обработка шести выгрузок Яндекс Метрики за ноябрь 2024 года."""
from datetime import timedelta

import pendulum
from airflow.sdk import DAG, task


def check_inputs():
    import metrika_analysis as ma
    ma.check_files()


def process_reports():
    import metrika_analysis as ma
    # Не передаём таблицы pandas между задачами через XCom.
    ma.run_pipeline()


def check_outputs():
    import pandas as pd
    import metrika_analysis as ma

    for name in ("daily_analysis", "hourly_analysis", "period_analysis",
                 "pages_analysis", "kpi"):
        path = ma.RESULTS / (name + ".csv")
        report = pd.read_csv(path, sep=";", encoding="utf-8-sig")
        # Контрольные итоги относятся только к этому демонстрационному периоду.
        if report["Визиты"].sum() != 10637 or report["Целевые визиты"].sum() != 757:
            raise ValueError(f"Итоги за ноябрь 2024 не совпадают в {path.name}")
        print(f"{path.name} — проверено, строк {len(report)}")


with DAG(
    dag_id="metrika_analysis",
    start_date=pendulum.datetime(2024, 12, 1, tz="Europe/Moscow"),
    schedule="0 9 * * *",
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 1, "retry_delay": timedelta(minutes=1)},
    tags=["metrika", "demo"],
) as dag:
    inputs = task(check_inputs)()
    analysis = task(process_reports)()
    outputs = task(check_outputs)()
    inputs >> analysis >> outputs
