FROM apache/airflow:3.1.7-python3.12
USER airflow
RUN pip install --no-cache-dir "apache-airflow==3.1.7" "pandas==2.3.3" \
    && python -c "import pandas; from airflow.sdk import DAG, task"
