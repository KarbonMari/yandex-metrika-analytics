"""Яндекс Метрика. Анализ шести выгрузок за один месяц, цель 3+ hits."""
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit
import sqlite3
import pandas as pd

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
DATABASE = ROOT / 'database'
RESULTS = ROOT / 'results'
DB = DATABASE / 'metrika.db'
FILES = ['daily.csv', 'daily_goals.csv', 'hourly.csv', 'hourly_goals.csv',
         'pages.csv', 'pages_goals.csv']


def check_files():
    for file in FILES:
        path = DATA / file
        if not path.is_file():
            raise FileNotFoundError(path)
        if path.stat().st_size == 0:
            raise ValueError(f'Пустой файл {file}')
    print('Проверено файлов:', len(FILES))


def load_data():
    tables = {}
    for file in FILES:
        path = DATA / file
        df = pd.read_csv(path, encoding='utf-8-sig')
        if df.empty:
            raise ValueError(f'Нет данных в {file}')
        tables[path.stem] = df
        print(file, 'строк с итогами:', len(df))
    return tables


def prepare_data(tables):
    clean_tables, totals = {}, {}
    for name, source in tables.items():
        df = source.copy()
        df.columns = df.columns.str.strip()
        mask = df.iloc[:, 0].eq('Итого и средние').fillna(False)
        if mask.sum() != 1:
            raise ValueError(f'Проверьте итоговую строку {name}')
        totals[name] = df.loc[mask].iloc[0].copy()
        df = df.loc[~mask].dropna(how='all').drop_duplicates().reset_index(drop=True)
        if df.empty:
            raise ValueError(f'После очистки нет данных в {name}')
        clean_tables[name] = df
    return clean_tables, totals


def validate_data(clean_tables, totals):
    target = ['Целевые визиты (3+ hits)', 'Целевые посетители (3+ hits)', 'Конверсия (3+ hits)']
    required = {
        'daily': ['Интервал дат визита', 'Визиты', 'Посетители', 'Просмотры', 'Отказы', 'Время на сайте'],
        'daily_goals': ['Интервал дат визита', *target, 'Достижения цели (3+ hits)'],
        'hourly': ['Час визита', 'Визиты', 'Просмотры'],
        'hourly_goals': ['Час визита', *target],
        'pages': ['Страница входа', 'Визиты'],
        'pages_goals': ['Страница входа', 'Целевые визиты (3+ hits)', 'Достижения цели (3+ hits)']
    }
    for name, columns in required.items():
        df = clean_tables[name]
        missing = set(columns) - set(df.columns)
        if missing:
            raise ValueError(f'В таблице {name} отсутствуют столбцы: {missing}')
        if df[columns].isna().any().any() or df[columns[0]].duplicated().any():
            raise ValueError(f'Пропуски или повторяющиеся ключи в {name}')
        for col in columns[1:]:
            if col == 'Время на сайте':
                values = pd.to_timedelta(df[col]).dt.total_seconds()
            else:
                values = pd.to_numeric(df[col], errors='raise')
                df[col] = values
            if (values < 0).any() or values.isna().any():
                raise ValueError(f'Проверьте {name}, {col}')
            if col in ['Отказы', 'Конверсия (3+ hits)'] and (values > 1).any():
                raise ValueError(f'Доля больше 1 в {name}, {col}')
        metric = 'Целевые визиты (3+ hits)' if name.endswith('_goals') else 'Визиты'
        if df[metric].sum() != totals[name][metric]:
            raise ValueError(f'Итоги не совпадают в {name}')
        print(f'Таблица {name} успешно проверена')


def calculate_metrics(clean_tables, totals):
    daily = clean_tables['daily']
    visits = daily['Визиты'].sum()
    users = totals['daily']['Посетители']
    views = daily['Просмотры'].sum()
    goals = clean_tables['daily_goals']['Целевые визиты (3+ hits)'].sum()
    goal_users = totals['daily_goals']['Целевые посетители (3+ hits)']
    if visits <= 0 or users <= 0:
        raise ValueError('Нет визитов или посетителей')
    seconds = pd.to_timedelta(daily['Время на сайте']).dt.total_seconds()
    return pd.DataFrame([{
        'Визиты': visits, 'Посетители': users, 'Просмотры': views,
        'Целевые визиты': goals, 'Целевые посетители': goal_users,
        'Конверсия визитов': goals / visits, 'Конверсия посетителей': goal_users / users,
        'Глубина просмотра': views / visits,
        'Отказы': (daily['Отказы'] * daily['Визиты']).sum() / visits,
        'Время на сайте, сек': (seconds * daily['Визиты']).sum() / visits
    }])


def _join_goal(base, target, key, daily=False):
    # Дни и часы объединяем по одному ключу. У страниц отдельная логика.
    names = {'Конверсия (3+ hits)': 'Конверсия Метрики'}
    if daily:
        names['Достижения цели (3+ hits)'] = 'Достижения цели'
    names['Целевые визиты (3+ hits)'] = 'Целевые визиты'
    names['Целевые посетители (3+ hits)'] = 'Целевые посетители'
    if set(base[key]) != set(target[key]):
        raise ValueError(f'Проверьте совпадение значений поля {key} в двух отчётах')
    result = base.merge(target[[key, *names]].rename(columns=names),
                        on=key, how='left', validate='one_to_one')
    result['Конверсия визитов'] = result['Целевые визиты'] / result['Визиты'].replace(0, float('nan'))
    return result


def analyze_daily(clean_tables):
    base = clean_tables['daily'].copy()
    target = clean_tables['daily_goals'].copy()
    key = 'Интервал дат визита'
    for df in (base, target):
        df[key] = pd.to_datetime(df[key], format='%Y-%m-%d')
    base['Время на сайте, сек'] = pd.to_timedelta(base['Время на сайте']).dt.total_seconds()
    result = _join_goal(base, target, key, daily=True)
    result['Конверсия посетителей'] = result['Целевые посетители'] / result['Посетители'].replace(0, float('nan'))
    result['Отклонение'] = (result['Конверсия визитов'] - result['Конверсия Метрики']).abs()
    if (result['Отклонение'] > 1e-6).any():
        raise ValueError('Расхождение дневной конверсии')
    return result.sort_values(key).reset_index(drop=True)


def analyze_hourly(clean_tables):
    result = _join_goal(clean_tables['hourly'], clean_tables['hourly_goals'], 'Час визита')
    result['Час'] = pd.to_datetime(result['Час визита'], format='%H:%M').dt.hour
    if len(result) != 24 or set(result['Час']) != set(range(24)):
        raise ValueError('Ожидаются 24 часа')
    result = result.sort_values('Час').reset_index(drop=True)
    result['Период суток'] = pd.cut(result['Час'], bins=[0, 6, 12, 18, 24],
                                   labels=['Ночь', 'Утро', 'День', 'Вечер'], right=False)
    periods = result.groupby('Период суток', observed=True)[
        ['Визиты', 'Целевые визиты', 'Просмотры']].sum().reset_index()
    visits = periods['Визиты'].replace(0, float('nan'))
    periods['Доля трафика'] = periods['Визиты'] / result['Визиты'].sum()
    periods['Конверсия'] = periods['Целевые визиты'] / visits
    periods['Глубина просмотра'] = periods['Просмотры'] / visits
    return result, periods


# 9. Страницы входа
def clean_url(url):
    """Для демосчётчика объединяем варианты с разными параметрами и якорями."""
    if pd.isna(url):
        raise ValueError('Не указан URL')
    parts = urlsplit(str(url).strip())
    if not parts.netloc:
        raise ValueError('Ожидался полный адрес страницы входа')
    return parts.netloc + parts.path


def analyze_pages(clean_tables):
    pages = clean_tables['pages'].copy()
    goals = clean_tables['pages_goals'].copy()

    # Отсутствие целевого визита можно считать нулём только после сверки.
    if not set(goals['Страница входа']).issubset(set(pages['Страница входа'])):
        raise ValueError('В отчёте целей есть URL, которых нет в общем отчёте')

    for df in (pages, goals):
        df['Чистый URL'] = df['Страница входа'].apply(clean_url)

    # Группируем до соединения, чтобы избежать повторного учёта.
    visits = pages.groupby('Чистый URL', as_index=False)['Визиты'].sum()
    targets = goals.groupby('Чистый URL', as_index=False)[[
        'Целевые визиты (3+ hits)', 'Достижения цели (3+ hits)'
    ]].sum().rename(columns={
        'Целевые визиты (3+ hits)': 'Целевые визиты',
        'Достижения цели (3+ hits)': 'Достижения цели'
    })

    result = visits.merge(targets, on='Чистый URL', how='left', validate='one_to_one')
    for col in ['Целевые визиты', 'Достижения цели']:
        result[col] = result[col].fillna(0).astype(int)

    total = result['Визиты'].sum()
    if total <= 0 or (result['Целевые визиты'] > result['Визиты']).any():
        raise ValueError('Проверьте число визитов по страницам')
    result['Конверсия'] = result['Целевые визиты'] / result['Визиты'].replace(0, float('nan'))
    result['Доля трафика'] = result['Визиты'] / total
    return result.sort_values('Визиты', ascending=False, kind='stable').reset_index(drop=True)


# Соответствие между именами таблиц SQLite и именами файлов для DataLens.
REPORT_FILES = {
    'daily': 'daily_analysis.csv',
    'hourly': 'hourly_analysis.csv',
    'periods': 'period_analysis.csv',
    'pages': 'pages_analysis.csv',
    'kpi': 'kpi.csv'
}


# 10. Собираем пять отчётов в один словарь.
def build_reports(clean_tables, totals):
    kpi = calculate_metrics(clean_tables, totals)
    daily = analyze_daily(clean_tables)
    hourly, periods = analyze_hourly(clean_tables)
    pages = analyze_pages(clean_tables)
    return {'daily': daily, 'hourly': hourly, 'periods': periods,
            'pages': pages, 'kpi': kpi}


# 11. Сохраняем результаты SQL-анализа в отдельные таблицы.
def save_database(reports):
    DATABASE.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DB)) as conn:
        for name in REPORT_FILES:
            df = reports[name]
            if df.empty:
                raise ValueError(f'Нет данных для таблицы {name}')
            df.to_sql(name, conn, if_exists='replace', index=False)
            print(f'SQLite: {name}, строк: {len(df)}')
        conn.commit()


# 12. Сверяем показатели SQLite с расчётами Python.
def validate_sql(reports):
    from math import isclose

    if not DB.is_file():
        raise FileNotFoundError(DB)

    # Конверсии и отказы здесь хранятся как доли, как и в Python.
    query = """
        SELECT
            SUM("Визиты") AS "Визиты",
            SUM("Просмотры") AS "Просмотры",
            SUM("Целевые визиты") AS "Целевые визиты",
            1.0 * SUM("Целевые визиты") / NULLIF(SUM("Визиты"), 0)
                AS "Конверсия визитов",
            1.0 * SUM("Просмотры") / NULLIF(SUM("Визиты"), 0)
                AS "Глубина просмотра",
            SUM("Отказы" * "Визиты") / NULLIF(SUM("Визиты"), 0)
                AS "Отказы",
            SUM("Время на сайте, сек" * "Визиты") / NULLIF(SUM("Визиты"), 0)
                AS "Время на сайте, сек"
        FROM daily
    """
    expected = reports['kpi'].iloc[0]

    with closing(sqlite3.connect(DB)) as conn:
        # Имена таблиц берутся только из фиксированного списка REPORT_FILES.
        for name in REPORT_FILES:
            count, visits, goals = conn.execute(
                f'SELECT COUNT(*), SUM("Визиты"), SUM("Целевые визиты") FROM "{name}"'
            ).fetchone()
            if count != len(reports[name]):
                raise ValueError(f'Не совпадает количество строк в {name}')
            if visits != expected['Визиты'] or goals != expected['Целевые визиты']:
                raise ValueError(f'Не совпадают итоги визитов в {name}')

        actual = pd.read_sql_query(query, conn).iloc[0]
        for metric, value in actual.items():
            if pd.isna(value) or not isclose(value, expected[metric], rel_tol=1e-8, abs_tol=1e-10):
                raise ValueError(f'Расхождение по показателю {metric}')

    print('Проверены пять таблиц и семь KPI. Расхождений нет.')
    return actual


# 13. Выгружаем файлы для DataLens и проверяем чтение с диска.
def export_csv(reports):
    RESULTS.mkdir(parents=True, exist_ok=True)
    for name, filename in REPORT_FILES.items():
        path = RESULTS / filename
        df = reports[name]
        df.to_csv(path, index=False, encoding='utf-8-sig', sep=';', date_format='%Y-%m-%d')
        saved = pd.read_csv(path, encoding='utf-8-sig', sep=';')
        if saved.shape != df.shape or list(saved.columns) != list(df.columns):
            raise ValueError(f'Не совпадают размеры или заголовки {filename}')
        for col in ['Визиты', 'Целевые визиты']:
            if saved[col].sum() != df[col].sum():
                raise ValueError(f'Не совпадает сумма {col} в {filename}')
        print(f'CSV проверен: {filename}, строк: {len(saved)}')


# 14. Общий запуск обработки.
def run_pipeline():
    check_files()
    tables = load_data()
    clean_tables, totals = prepare_data(tables)
    validate_data(clean_tables, totals)
    reports = build_reports(clean_tables, totals)
    save_database(reports)
    validate_sql(reports)
    export_csv(reports)
    kpi = reports['kpi'].iloc[0]
    print(f"Готово. Визиты: {int(kpi['Визиты'])}, "
          f"целевые визиты: {int(kpi['Целевые визиты'])}, "
          f"конверсия: {kpi['Конверсия визитов']:.2%}")
    return reports


# При импорте из Jupyter и Airflow обработка сама не запускается.
if __name__ == '__main__':
    run_pipeline()
