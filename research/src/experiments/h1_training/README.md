# H1. Дообучение ruBERT для классификации отзывов

Один заранее зафиксированный рецепт сравнивает полноценно дообученный RuBERT с замороженной B2 (TF-IDF + логистическая регрессия) на тех же 1 200 Gold-отзывах Wildberries и тех же пяти `item_group_id`-folds. Каждый отзыв предсказывается моделью, которая обучалась на четырёх других folds. Параметры фиксированы заранее: 2 эпохи, AdamW с 2×10⁻⁵, batch 8, 256 токенов, seed 42, обратно пропорциональные веса классов. Набор входных полей совпадает с B2: текст и заказанный размер, если он указан. Для RuBERT длина входа ограничена 256 токенами. Яндекс Маркет используется отдельной командой после заморозки модели.

Основная метрика — Direction Macro-F1 по трём направлениям на строках с Gold fit-сигналом. `no_signal` вместо направления считается ошибкой. Дополнительно считаются Signal F1, четырёхклассовая Macro-F1, accuracy, матрица ошибок и Coverage вместе с качеством принятых прогнозов при пороге 0,60. Метрики выдаются для тех же строк B2 и RuBERT по каждому fold и по всем OOF-прогнозам. Источники контрольных сумм — [заморозка B2](../../../config/frozen_review_model_v1.json) и [манифест аудита](../../../outputs/external_audit/2026-10-24/manifest.json).

## Проверки и запуск

Из корня репозитория:

```bash
python3 -B research/src/experiments/h1_training/train_rubert.py validate
python3 -B research/src/experiments/h1_training/train_rubert.py smoke
```

`validate` проверяет SHA-256 исходных файлов, соединение по `review_id`, полноту пяти folds и отсутствие утечек товарных групп. `smoke` гоняет те же шаги обучения и OOF-оценки на маленьком BERT и 20 вымышленных отзывах. Результаты smoke характеризуют выполнение кода.

Для реального запуска требуется Python 3.11+, PyTorch 2.6+, Transformers 5.8, scikit-learn 1.5+ и GPU. Модель весит около 714 МБ, сохранённый результат занимает сопоставимый объём. Базовый checkpoint привязан к [точной ревизии DeepPavlov](https://huggingface.co/DeepPavlov/rubert-base-cased/commit/4036cab694767a299f2b9e6492909664d9414229) и [SHA-256 весов](https://huggingface.co/DeepPavlov/rubert-base-cased/blob/main/pytorch_model.bin). По умолчанию скрипт ищет его в локальном кэше. `--checkpoint` позволяет указать папку с копией тех же официальных весов. `--allow-download` явно разрешает скачать их. В выходной папке сохраняются OOF-прогнозы, сравнительный отчёт, итоговая модель и её хэши. Итоговый RuBERT обучается на всех WB-строках по тому же рецепту после OOF-прогона.

```bash
python3 research/src/experiments/h1_training/train_rubert.py train --device cuda --output /absolute/path/h1_rubert_run
```

Если нет доступного ускорителя, используйте [ноутбук Colab](../../../notebooks/01_h1_rubert_colab.ipynb) и [архив с кодом](../../../outputs/experiments/h1/h1_colab_code.zip). Для официального прогона нужен разрешённый на работу с Gold удалённый вычислительный контур. При таком разрешении дополнительно загрузите три файла этапа WB: `review_level_dataset_v1_1.csv`, `review_group_folds_v1_1.csv`, `B2_tfidf_logistic_regression_oof_predictions.csv`. Аудит Яндекс Маркета остаётся локально.

При ручном запуске без ноутбука положить оба `.py` из этой папки в runtime и установить недостающие зависимости:

```python
%pip install "transformers==5.8.0" "scikit-learn>=1.5,<2" safetensors
```

В следующей ячейке:

```python
!python /content/train_rubert.py train --device cuda --allow-download --gold /content/review_level_dataset_v1_1.csv --folds /content/review_group_folds_v1_1.csv --b2-oof /content/B2_tfidf_logistic_regression_oof_predictions.csv --output /content/h1_rubert_run
```

После сверки WB-результатов забрать папку с замороженным кандидатом. Для внешнего аудита требуется отдельная команда с `--run-dir`. Она проверяет сохранённые веса, конфигурацию и хэши до чтения аудита. Отчёт содержит общий результат и результаты по `fit_keyword` и `random_no_keyword` рядом с сохранёнными прогнозами B2. Первый аудит сохраняется в `yandex_audit`; проверка выполняется один раз для уже замороженного кандидата. Если мощности CPU хватает только для инференса, аудировать можно локально с `--device cpu`.

```bash
python3 research/src/experiments/h1_training/train_rubert.py audit --device cpu --run-dir /absolute/path/h1_rubert_run
```

Проверено локально: 1 200 Gold-строк, 40 групп и пять folds (254, 238, 230, 241, 237). Контроль B2 воспроизвёл Direction Macro-F1 0,753522, Signal F1 0,822417, 4-class Macro-F1 0,702212 и Coverage 0,530. Синтетический прогон tiny BERT завершился успешно.

8 декабря 2026 года полное дообучение завершено на локальном Apple GPU через MPS. Для экономии памяти использовались gradient checkpointing и паддинг до кратной 16 длины. После финального обучения модель заморожена. Аудит на 300 отзывах Яндекс Маркета выполнен на локальном CPU. [Результаты Wildberries и Яндекс Маркета](../../../outputs/experiments/h1/rubert_mps_20261208_checkpointing/RESULTS.md)
