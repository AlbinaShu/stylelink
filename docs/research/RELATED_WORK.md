# Близкие исследования

## Основной близкий аналог: Baier (2019)

Вероятное упоминание «статьи Байера» относится к работе Stephan Baier:

> Baier, S. (2019). *Analyzing Customer Feedback for Product Fit Prediction*. Workshop on Recommender Systems in Fashion, 13th ACM Conference on Recommender Systems, Copenhagen. arXiv:1908.10896.

Первоисточники: [arXiv](https://arxiv.org/abs/1908.10896), [PDF FashionXRecsys](https://research.zalando.com/fashionxrecsys/workshop-files/fashionxrecsys2019_paper_14.pdf).

### Постановка задачи

Baier рассматривает извлечение структурированного fit-сигнала из естественного текста как предварительный этап системы рекомендации размера:

```text
review text -> fit / small / large
```

Это напрямую соответствует review-level ядру AI StyleLink:

```text
review_text -> no_signal / true_to_size / runs_small / runs_large
```

В статье задача ограничена извлечением сигнала из текста; интеграция результата с системой рекомендации размера оставлена для дальнейшей работы.

### Данные и модели

В работе использованы англоязычные датасеты ModCloth и RentTheRunway, содержащие соответственно 76 059 и 192 523 записи. Структурированная fit-метка уже присутствует в исходных данных. Сравниваются:

- majority-class baseline;
- TF-IDF + linear classifier;
- усреднённые GloVe embeddings + linear classifier;
- ULMFit с fine-tuning;
- BERT с fine-tuning.

Опубликованные Micro-F1, совпадающие с accuracy в этой однозначной многоклассовой постановке:

| Метод | ModCloth | RentTheRunway |
|---|---:|---:|
| Majority class | 0.6892 | 0.7396 |
| TF-IDF + LR | 0.7899 | 0.8033 |
| Mean GloVe + LR | 0.7124 | 0.7471 |
| ULMFit fine-tuned | **0.8269** | **0.8420** |
| BERT fine-tuned | 0.8113 | не завершён |

TF-IDF оказался сильным классическим baseline. Автор объясняет это тем, что разреженное представление позволяет линейному классификатору легко использовать явную fit-лексику, тогда как усреднение embeddings может размывать такой сигнал. Лучший результат дал ULMFit; обучение BERT на более крупном RTR-наборе было остановлено из-за вычислительной стоимости.

### Особенно важная связь с AI StyleLink

Baier отмечает, что при переходе от специально собранной fit-обратной связи к обычным отзывам потребуется четвёртый класс для текстов без информации о размере. В AI StyleLink это реализовано классом `no_signal` и отдельной метрикой Signal F1.

Работа Baier поддерживает:

- постановку review-level fit extraction как supervised text classification;
- включение TF-IDF + Logistic Regression в обязательные baseline;
- раздельную оценку обнаружения сигнала и направления посадки на обычных отзывах;
- осторожное отношение к усложнению модели, если простой лексический baseline уже силён.

### Отличия и самостоятельный вклад AI StyleLink

| Baier (2019) | AI StyleLink |
|---|---|
| Англоязычные ModCloth и RentTheRunway | Русскоязычные Wildberries и Яндекс Маркет |
| Готовые структурированные fit-метки | Собственная двойная ручная разметка и adjudication |
| Три класса `fit/small/large` | Четыре класса, включая `no_signal` |
| Случайный train/test split | Frozen group folds по товару без leakage |
| Micro-F1/accuracy | Signal F1, Direction Macro-F1 и 4-class Macro-F1 |
| TF-IDF, GloVe, fine-tuned ULMFit и BERT | B0/B1/B2 и frozen ruBERT/DistilRuBERT |
| Нет межплатформенной проверки | External audit WB -> Яндекс Маркет |
| Нет item-level эксперимента | Equal-weight и informativeness-weighted exploratory aggregation |
| Интеграция с size recommendation оставлена на будущее | B2 интегрирована в локальный ML API; персональный S/M/L остаётся отдельным этапом |

### Ограничение прямого сравнения

Числа Baier нельзя напрямую сравнивать с метриками AI StyleLink: различаются язык, источники, объём и происхождение меток, число классов, разбиение и метрики. Кроме того, BERT у Baier дообучался end-to-end, а ruBERT и DistilRuBERT в текущем эксперименте AI StyleLink использовались только как frozen feature extractors с Logistic Regression. Поэтому работа является обоснованием постановки и baseline, но не прямым численным benchmark.

### Формулировка для текста ВКР

> Наиболее близкой к настоящему исследованию является работа Baier (2019), в которой извлечение информации о размерном соответствии из пользовательских отзывов формулируется как классификация текста на классы `fit`, `small` и `large`. Автор сравнивает TF-IDF с линейным классификатором, GloVe, ULMFit и BERT и показывает, что TF-IDF уже является сильным baseline. Для перехода к обычным отзывам Baier предлагает добавить класс текстов без информации о размере. В настоящей работе данное направление развивается для русскоязычных отзывов Wildberries и Яндекс Маркета посредством класса `no_signal`, группового протокола оценки, внешней межплатформенной проверки и последующей агрегации прогнозов на уровне товара.

### BibTeX

```bibtex
@article{baier2019analyzing,
  title   = {Analyzing Customer Feedback for Product Fit Prediction},
  author  = {Baier, Stephan},
  journal = {arXiv preprint arXiv:1908.10896},
  year    = {2019}
}
```

## Агрегация отзывов для прогноза посадки: Chatterjee et al. (Flipkart, 2022)

> Chatterjee, O., Ram Tej, J., & Dasaraju, N. V. (2022). *Incorporating Customer Reviews in Size and Fit Recommendation systems for Fashion E-Commerce*. SIGIR Workshop on eCommerce, 5 с. [arXiv:2208.06261](https://arxiv.org/abs/2208.06261).

**Подход.** Основная модель предсказывает, будет ли товар мал, впору или велик **конкретному покупателю**. Авторы усредняют векторы отзывов о товаре и добавляют их к признакам товара и покупателя (§ 3). Ближайший к агрегации AI StyleLink вариант — `Only Reviews`: модель классифицирует отдельные отзывы, а класс товара определяется большинством голосов (§ 4.2). В обоих вариантах нет отдельных весов за информативность отзывов.

**Проверка.** В статье описана offline-оценка на исторических данных покупок, возвратов и отзывов для четырёх категорий одежды (train/validation/test — 80/10/10; метрика — Macro-F1). Классы `small` и `large` выводились из причины возврата, а отсутствие возврата считалось прокси для `fit`. Лучший вариант с отзывами и признаками товара и покупателя улучшил Macro-F1 на 1,37–4,31% относительно SFNet без отзывов. Вариант `Only Reviews` уступил SFNet во всех четырёх категориях (§ 4–5, таблица 3). Пользовательский эксперимент, A/B-тест и измерение снижения возвратов после внедрения не описаны.

**Связь с AI StyleLink.** `Only Reviews` — пример объединения прогнозов по отзывам без весов информативности. У нас equal-weight усредняет вероятности направлений, а не подсчитывает голоса за класс. Качество классификации мы измеряем по ручным меткам отдельных отзывов; их основная модель оценивается по исходам покупок. Поэтому Macro-F1 напрямую не сопоставим. Работа не отвечает на вопрос, улучшает ли взвешивание по информативности итоговую оценку товара; наш pilot на 40 товарах тоже пока не устанавливает преимущество взвешивания.

```bibtex
@inproceedings{chatterjee2022incorporating,
  title     = {Incorporating Customer Reviews in Size and Fit Recommendation systems for Fashion E-Commerce},
  author    = {Chatterjee, Oishik and {Jaidam Ram Tej} and Dasaraju, Narendra Varma},
  booktitle = {SIGIR Workshop on eCommerce (SIGIR eCom '22)},
  year      = {2022},
  eprint    = {2208.06261},
  archivePrefix = {arXiv},
  url       = {https://arxiv.org/abs/2208.06261}
}
```

## Review informativeness и LLM pseudo-labels: Dogan et al. (2026)

> Dogan, M. E., Er, C., Kulunk, A., Eseoglu, M. F., & Sahin, H. B. (2026). *Auditing LLM Pseudo-Label Distillation for Review Informativeness at E-Commerce Scale*. arXiv:2611.13797v1. Препринт от 10 ноября 2026 года.

Первоисточник: [arXiv](https://arxiv.org/abs/2611.13797).

### Что исследовали

Авторы обучали компактные encoder-модели воспроизводить псевдометки `Gemini 3.1 Flash-Lite` на 5,34 млн турецкоязычных отзывов Hepsiburada. Целью была не классификация размерного соответствия, а общая **информативность отзыва** — наличие конкретного, полезного для покупки свидетельства о товаре. Использовалась порядковая шкала `0/1/2`: от отсутствия конкретного продуктового свидетельства до конкретной применимой информации.

Особенно важен двойной протокол оценки:

- teacher fidelity — насколько student-модель воспроизводит метки Gemini;
- editorial agreement — насколько Gemini и student-модели согласуются с независимой разметкой одного специалиста компании на 40 000 отзывах.

Добавление категории товара немного улучшило согласие с Gemini на полном strict new-SKU temporal test, но на размеченном chronological audit не улучшило и местами снизило согласие как с Gemini, так и с человеком. Авторы подчёркивают, что эти результаты получены на разных оценочных популяциях: они не доказывают универсальный вред категории, но показывают, что улучшение относительно AI-teacher нельзя автоматически считать улучшением относительно человеческого критерия.

### Связь с AI StyleLink

Эта работа помогает чётко разделить две разные величины:

1. **Общая информативность отзыва:** содержит ли текст конкретное полезное свидетельство о товаре.
2. **Свидетельство о размерном соответствии:** позволяет ли текст заключить `true_to_size`, `runs_small` или `runs_large` для товара.

Например, отзыв «при росте 180 см слишком короткое» информативен о длине изделия, но сам по себе не доказывает, что товар систематически маломерит. Поэтому `informativeness` в AI StyleLink нельзя трактовать как правильность fit-направления или автоматически использовать как коэффициент надёжности `2/1`.

Для item-level гипотезы это означает:

- изменение итогового решения после взвешивания ещё не является доказательством улучшения;
- веса должны быть обоснованы на независимом item-level Gold Standard или подобраны только на development-части и затем заморожены;
- сравнивать нужно equal-weight и weighted aggregation при сопоставимом coverage по заранее определённому критерию выигрыша;
- необходима отдельная человеческая оценка двух целей: общей информативности и корректности fit-сигнала.

Текущий pilot AI StyleLink на 40 товарах показал, что weighting изменил 3 из 40 решений, но без независимой item-level истины нельзя определить, стали ли эти решения лучше. Работа Dogan et al. усиливает именно этот методологический вывод.

### Ограничения применимости

- Это препринт, а не прошедшая рецензирование публикация.
- Исследование выполнено на турецком маркетплейсе и общей информативности, а не на русскоязычных отзывах об одежде и fit-классах.
- Human audit размечал один сотрудник без второго разметчика и adjudication.
- Высокое согласие student-модели с Gemini измеряет воспроизведение teacher, а не автоматически истинное качество.

### Связанная работа о надёжности LLM-as-a-judge

Bavaresco et al. (ACL 2025) сравнили 11 LLM с человеческими аннотациями на 20 NLP-задачах и обнаружили сильную зависимость надёжности от модели, датасета и оцениваемого свойства. Практический вывод для AI StyleLink совпадает: AI-разметка допустима как средство масштабирования, но критерий должен быть отдельно проверен на независимых человеческих метках.

Первоисточник: [ACL Anthology](https://aclanthology.org/2025.acl-short.20/), DOI: [10.18653/v1/2025.acl-short.20](https://doi.org/10.18653/v1/2025.acl-short.20).

### BibTeX

```bibtex
@article{dogan2026auditing,
  title   = {Auditing LLM Pseudo-Label Distillation for Review Informativeness at E-Commerce Scale},
  author  = {Dogan, M. Emin and Er, Cansu and Kulunk, Aysenur and Eseoglu, M. Furkan and Sahin, H. Bahadir},
  journal = {arXiv preprint arXiv:2611.13797},
  year    = {2026}
}

@inproceedings{bavaresco2025llms,
  title     = {{LLM}s instead of Human Judges? A Large Scale Empirical Study across 20 {NLP} Evaluation Tasks},
  author    = {Bavaresco, Anna and others},
  booktitle = {Proceedings of the 63rd Annual Meeting of the Association for Computational Linguistics (Volume 2: Short Papers)},
  pages     = {238--255},
  year      = {2025},
  doi       = {10.18653/v1/2025.acl-short.20}
}
```
