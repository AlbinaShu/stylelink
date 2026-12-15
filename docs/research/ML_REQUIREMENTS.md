# Требования к ML-модулю

Документ фиксирует минимальный контракт между исследованием и продуктовой интеграцией.

## Исследовательские гипотезы

Дальнейшая исследовательская часть организована вокруг трёх гипотез:

1. персональная категорийная рекомендация размера: параметры пользователя + таблица конкретного товара + взвешенный review-derived fit signal против size-chart-only;
2. structured query generation по категориям, стилю, ситуации и ограничениям против текущего неструктурированного запроса;
3. multi-market candidate pool + отдельный outfit-level reranking против сильнейшего single-market baseline при одинаковом candidate budget, общем бюджете и размерных ограничениях.

FashionCLIP применяется как baseline item–query relevance. Для утверждения о сочетаемости нужен отдельный score полного набора и человеческая оценка образов. Наличие, размер, бюджет и доставка являются жёсткими ограничениями и не должны компенсироваться высоким ML-score.

Подробный дизайн экспериментов находится в [HYPOTHESES_AND_LITERATURE.md](HYPOTHESES_AND_LITERATURE.md).

## Границы компонентов

Три дипломных эксперимента проверяют персональный размер, релевантность поисковой выдачи и качество полных образов. B2 подключена по умолчанию в коде API определения fit-сигнала. Zero-shot доступен через настройку backend. Офлайн-тест H1 сравнивает A0 по таблице продавца, A1 с равными весами отзывов и A2 с весами по информативности. [Протокол H1](H1_FITTING_PILOT.md) · [Статус всех проверок](RESEARCH_STATUS.md)

## Вход review-level модели

Обязательные поля:

- `review_id`;
- `item_group_id`;
- `text`.

Пустые отзывы сохраняются для знаменателя Coverage и пропускаются при инференсе. Короткие непустые отзывы подаются без порога длины. Поле `source` сохраняется для оценивания по площадкам. Параметры тела из текста отзыва, зоны, действие и согласованность остаются диагностическими полями. Информативность используется как исследуемый вес. Мерки самого пользователя нужны отдельно для расчёта размера по таблице.

## Выход review-level модели

```json
{
  "review_id": "...",
  "label": "runs_small",
  "confidence": 0.81,
  "accepted": true,
  "model_version": "frozen_review_model_v1"
}
```

Допустимые `label`: `no_signal`, `true_to_size`, `runs_small`, `runs_large`. Для замороженной B2 `accepted = confidence >= 0.60`.

## Замороженная конфигурация

- Модель: word/char TF-IDF + class-balanced Logistic Regression.
- Версия данных: `review_level_dataset_v1_1`.
- Split: `review_group_folds_v1_1`.
- Порог confidence/abstain: `0.60`.
- Конфигурация и hashes: [`../../research/config/frozen_review_model_v1.json`](../../research/config/frozen_review_model_v1.json).

Изменение данных, признаков, параметров или порога требует новой версии модели и повторной validation-оценки. Yandex audit нельзя использовать для настройки.

## Item-level агрегация

Агрегатор получает только принятые review-level прогнозы одной версии модели.

- Equal-weight: вес каждого отзыва `1`.
- Informativeness-weighted: `high = 2`, `not_high = 1`.
- При недостаточном или противоречивом сигнале возвращается `abstain`.

Текущий pilot не определил лучший метод. До появления item-level Gold production-вариантом следует считать более простой equal-weight, а weighted хранить как экспериментальный.

Текущая реализация B2:

- берёт до 20 уникальных пар `текст + заказанный размер` на товар;
- не использует keyword-фильтр;
- принимает направленный review-сигнал при `confidence >= 0.60` и классе не `no_signal`;
- нормализует вероятности по трём направлениям и усредняет их с одинаковым весом;
- возвращает ответ при item-level confidence `>= 0.60`, иначе `insufficient_evidence`;
- оставляет `recommended_size = null`.

Это продуктовая реализация exploratory equal-weight метода, а не доказательство его item-level точности.

## Ответ item-level сервиса

```json
{
  "item_group_id": "...",
  "fit_signal": "runs_small",
  "confidence": 0.74,
  "abstain": false,
  "accepted_reviews": 8,
  "aggregation": "equal_weight",
  "review_model_version": "frozen_review_model_v1"
}
```

Персональный `recommended_size` не выводится без параметров пользователя и размерной сетки.

## Оценка

Review-level:

- Signal F1;
- Direction Macro-F1;
- precision/recall по классам;
- confusion matrix;
- calibration и Risk@Coverage;
- размер модели и время инференса.

Item-level при наличии независимого Gold:

- Error Rate и Macro-F1;
- Coverage;
- Risk@Coverage;
- парное сравнение equal-weight и weighted на одинаковых прогнозах.

При проверке H1 сравнивать Fit Acceptance на общей подвыборке примерок и Coverage на всех запланированных парах. Для H2 использовать NDCG@5 по слепым оценкам выдачи при одинаковом числе кандидатов. Для H3 оценивать успешность полного образа по соответствию запросу и сочетаемости после проверки бюджета, наличия и размера. [Методология](HYPOTHESES_AND_LITERATURE.md)

## Воспроизводимость

- Использовать замороженные folds и версии артефактов.
- Хранить manifest, SHA-256, параметры среды и model version.
- Не перезаписывать raw, Gold, frozen model и отчёты.
- Отделять offline research metrics от поведения локального сайта.

## Переключение реализации

- `FIT_MODEL_BACKEND=b2` — замороженная B2, значение по умолчанию.
- `FIT_MODEL_BACKEND=zero_shot` — прежний MiniLM fallback.
- Артефакт B2 проверяется по SHA-256 до загрузки.
- Активное значение доступно в `GET /health` как `fit_backend`.
- Изменение настройки требует rebuild/restart ML-контейнера.
