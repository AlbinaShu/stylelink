# Research outputs

Метрики, графики, таблицы и отчёты экспериментов. Каждый результат должен ссылаться на версию processed dataset, конфигурацию модели и commit кода.

`annotation_agreement/2026-10-20/` содержит отчёты Cohen’s Kappa для нормализованной двойной разметки v3 до adjudication.

`adjudication/2026-10-20/` содержит завершённую книгу `adjudication_primary_v1.xlsx` с инструкцией и 849 уникальными спорными отзывами. Все строки имеют статус `complete`; provenance решений сохранён в книге и manifest.

`eda/2026-10-21/` сохранён как предыдущая версия EDA только по Wildberries.

`eda/2026-10-24/` содержит актуальный межплатформенный EDA: Markdown-отчёт, PNG-графики, CSV-таблицы, сравнение WB и Яндекс Маркета, отдельный анализ внешнего audit-набора, результаты простой ablation-проверки и manifest с контрольными суммами.

`benchmarks/review_level/2026-10-24/` содержит OOF predictions и метрики B0, B1, B2, frozen ruBERT и frozen DistilRuBERT, classifier artifacts, confusion matrices, reliability diagram, threshold/coverage plot и итоговый отчёт. Выбрана B2; frozen-конфигурация хранится в `research/config/frozen_review_model_v1.json`.

`benchmarks/informativeness/2026-10-24/` содержит бинарный служебный benchmark `high` против `not_high`, использованный в exploratory item-level pilot.

`external_audit/2026-10-24/` содержит однократную оценку замороженной B2 на 300 размеченных отзывах Яндекс Маркета: построчные predictions, общие и постратовые метрики, transfer comparison и manifest.

`item_level_pilot/2026-10-24/` содержит exploratory-сравнение equal-weight и `high=2 / not_high=1` на 40 development-группах. Для оценки item-level accuracy нужен независимый эталон.

## Декабрьские результаты

- [Дообучение RuBERT](experiments/h1/rubert_mps_20261208_checkpointing/RESULTS.md) содержит OOF-результаты Wildberries, внешний аудит Яндекс Маркета и манифест заморозки.
- [H1](experiments/h1/pilot_2026-12-14/README.md) содержит снимок доступности размеров, решения о применимости 132 отзывов и пересчёт A0/A1/A2.
- [Дополнительные товары H1](experiments/h1/candidates_2026-12-16/README.md) содержат проверку 22 отзывов на применимость, актуальные варианты и пары доступных размеров для примерок.
- [H2](../../docs/research/h2_offline/README.md) содержит парные тесты B v2/B v3 на локальном Qwen и GigaChat, синтетические сценарии и сохранённые ответы.
- [H3](experiments/h3/wb_archive_pilot_20261214/RESULTS.md) содержит исходное и обратное ранжирование 12 комплектов и пакет для слепой оценки.
- [Замена юбки для H1](experiments/h1/skirt_replacement_2026-12-16/README.md) содержит подтверждённые варианты доставки и три пары для технического пилота.
- [Сравнение A и B v3](experiments/h2/h2_ab_v3_2026-12-16/README.md) содержит ответы GigaChat, сравнение выдач на архивном снимке и слепой CSV.
