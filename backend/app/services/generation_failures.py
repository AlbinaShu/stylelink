import math

import httpx

from app.services.marketplaces.providers import ProviderError

# Only these messages and allowlisted context reach the client.
FAILURES = {
    "no_usable_products": (
        "Подходящие вещи не найдены",
        "По запросу не удалось найти товары с подтверждённым наличием, ценой и подходящими характеристиками.",
        "Попробуйте другой стиль, более широкий запрос или другой бюджет.",
    ),
    "no_products_with_compatible_sizes": (
        "Подходящие размеры не найдены",
        "У найденных вещей не удалось подтвердить размеры под указанные параметры.",
        "Проверьте мерки и попробуйте другой фасон или более широкий запрос.",
    ),
    "size_or_stock_unavailable": (
        "Наличие нужных размеров не подтверждено",
        "В проверенных предложениях не удалось подтвердить нужный размер или наличие товара в выбранном регионе.",
        "Проверьте параметры, попробуйте другой фасон или повторите подбор позже.",
    ),
    "missing_required_categories": (
        "Не удалось собрать полный комплект",
        "После проверки размеров, наличия и характеристик для части комплекта не осталось подходящих вещей.",
        "Попробуйте другой стиль, бюджет или менее подробный запрос.",
    ),
    "minimum_outfit_over_budget": (
        "Комплект выходит за бюджет",
        "Самый доступный комплект из подходящих найденных вещей дороже указанного бюджета.",
        "Увеличьте бюджет или попробуйте комплект с меньшим количеством вещей.",
    ),
    "no_complete_outfit_within_budget": (
        "Не удалось подобрать сочетающиеся вещи",
        "Из проверенных товаров не удалось собрать подходящий комплект в рамках бюджета.",
        "Попробуйте другой стиль или увеличьте бюджет.",
    ),
    "no_style_compatible_products": (
        "Не найдены вещи под выбранный стиль",
        "После проверки запроса и характеристик не осталось подходящих товаров.",
        "Упростите описание или выберите другой стиль.",
    ),
    "catalog_unavailable": (
        "Каталог временно недоступен",
        "Сервис поиска товаров вернул ошибку или не ответил вовремя.",
        "Повторите попытку позже.",
    ),
    "yandex_gender_target_unknown": (
        "Уточните товарную линию",
        "Для поиска одежды не удалось определить целевую товарную линию.",
        "Уточните, для кого выбирается одежда.",
    ),
    "yandex_gender_target_conflict": (
        "Уточните, для кого подбирается образ",
        "Запрос содержит противоречивую товарную линию или указывает на другого человека.",
        "Уточните запрос и параметры целевого пользователя.",
    ),
    "yandex_gender_mapping_unavailable": (
        "Фильтр товарной линии недоступен",
        "Для выбранной категории не подтверждён структурированный фильтр каталога.",
        "Повторите попытку позже.",
    ),
    "yandex_gender_filter_unverified": (
        "Фильтр товарной линии не подтверждён",
        "Каталог не подтвердил применение требуемого фильтра.",
        "Повторите попытку позже.",
    ),
    "yandex_gender_evidence_unknown": (
        "Не удалось подтвердить товарную линию",
        "В проверенных карточках недостаточно подтверждённых характеристик товарной линии.",
        "Повторите поиск позже или уточните запрос.",
    ),
    "yandex_gender_search_incomplete": (
        "Поиск по заданным фильтрам ограничен",
        "В проверенной части каталога подходящие карточки не найдены; выдача не исчерпана.",
        "Повторите попытку позже или уточните запрос.",
    ),
    "provider_limit": (
        "Поиск остановлен по лимиту сервиса",
        "Достигнут лимит обращений к сервису поиска товаров.",
        "Попробуйте позже или упростите запрос, чтобы уменьшить объём поиска.",
    ),
    "planner_unavailable": (
        "Не удалось подготовить подбор",
        "Сервис составления поискового запроса не смог подготовить список вещей.",
        "Попробуйте короткое описание с поводом и стилем или повторите попытку позже.",
    ),
    "outfit_service_unavailable": (
        "Сервис составления образов недоступен",
        "Товары найдены, но сервис сочетания вещей не смог завершить подбор.",
        "Повторите попытку позже.",
    ),
    "service_configuration": (
        "Подбор временно недоступен",
        "Один из сервисов поиска не готов к обработке запроса.",
        "Повторите попытку позже. Если ошибка повторится, сообщите номер подбора в поддержку.",
    ),
    "unknown": (
        "Не удалось завершить подбор",
        "Во время подбора произошла ошибка. Подробная причина не сохранена.",
        "Повторите попытку. Если ошибка повторится, сообщите номер подбора в поддержку.",
    ),
}
NO_MATCHES = {"no_usable_products", "no_products_with_compatible_sizes", "size_or_stock_unavailable",
              "missing_required_categories", "minimum_outfit_over_budget", "no_complete_outfit_within_budget",
              "no_style_compatible_products"}

_OFFICE_REASONS = {
    "unsupported_scope": ("Запрос вне текущего подбора", "Запрос требует неподдерживаемого состава или данных носителя.", "Уточните запрос."),
    "target_conflict": ("Уточните товарную линию", "Указана противоречивая товарная линия.", "Уточните, для кого подбирается образ."),
    "target_unknown": ("Уточните товарную линию", "Целевая товарная линия неизвестна.", "Уточните запрос."),
    "wearer_data_missing": ("Не хватает данных носителя", "Запрошен образ для другого человека без подтверждённых параметров.", "Уточните данные целевого пользователя."),
    "budget_unknown": ("Уточните бюджет", "Не удалось подтвердить допустимый бюджет комплекта.", "Укажите бюджет или явно разрешите подбор без лимита."),
    "integration_blocked": ("Конфигурация поиска недоступна", "Не подтверждены необходимые фильтры или их применимость.", "Повторите позже."),
    "filter_unverified": ("Фильтр каталога не подтверждён", "Каталог не подтвердил обязательный фильтр.", "Повторите позже."),
    "attr_unknown": ("Не удалось подтвердить обязательные данные", "Не хватило достоверных данных о товаре или запросе.", "Уточните запрос или повторите позже."),
    "transport_blocked": ("Поиск временно недоступен", "Сервис поиска или сборки вернул ошибку доступа или транспорта.", "Повторите позже."),
    "search_limit_blocked": ("Поиск не исчерпан", "В проверенной части выдачи подходящий комплект не подтверждён.", "Повторите позже."),
    "assembler_coverage_limit": ("Не удалось сформировать проверенный образ", "Результат сборки не доказывает отсутствие подходящих комбинаций.", "Повторите позже."),
    "final_constraint_fail": ("Образ не прошёл итоговую проверку", "Возвращённые комплекты нарушают обязательные условия или план.", "Повторите позже."),
    "plan_invalid": ("Поисковый план отклонён", "Список вещей не прошёл проверку состава или условий.", "Уточните запрос."),
    "parse_invalid": ("Не удалось прочитать поисковый план", "Ответ планировщика не соответствует схеме.", "Повторите позже."),
    "target_text_conflict": ("Поисковая фраза противоречит товарной линии", "План содержит противоположную товарную линию.", "Уточните запрос."),
    "clean_semantic_loss": ("Не удалось сохранить условия поисковой фразы", "При обработке фразы потеряна характеристика товара.", "Повторите позже."),
    "role_missing": ("Не удалось собрать все позиции плана", "Отсутствует подтверждённая позиция утверждённого комплекта.", "Повторите позже."),
    "proven_exhausted": ("Подходящие товары не найдены", "Проверенная область поиска исчерпана, подходящий комплект отсутствует.", "Измените требования или бюджет."),
}
FAILURES.update({"office_"+k:v for k,v in _OFFICE_REASONS.items()})
NO_MATCHES.add("office_proven_exhausted")


def safe_details(values: dict | None) -> dict:
    values = values or {}
    result = {}
    categories = {"top", "bottom", "dress", "outerwear", "shoes", "accessory"}
    if isinstance(values.get("missing"), list):
        result["missing"] = [value for value in values["missing"] if isinstance(value, str) and value in categories]
    for key in ("minimum_outfit_price", "budget"):
        value = values.get(key)
        if isinstance(value, (int, float)) and math.isfinite(value) and value >= 0:
            result[key] = round(value, 2)
    return result


def failure_for_exception(error: Exception, stage: str | None) -> str:
    if isinstance(error, ProviderError):
        reason = str(error)
        if reason in FAILURES:
            return reason
        if reason == "no_category_compatible_products":
            return "no_style_compatible_products"
        if reason == "fashionclip_no_outfits_after_feasible_preflight":
            return "no_complete_outfit_within_budget"
        if reason == "provider_call_budget_exhausted" or error.status == 429:
            return "provider_limit"
        if error.status in {401, 402, 403} or "not configured" in reason:
            return "service_configuration"
        if reason == "empty_search_plan":
            return "planner_unavailable"
        return "catalog_unavailable"
    if isinstance(error, (httpx.TimeoutException, TimeoutError)):
        return "planner_unavailable" if stage == "generating_queries" else "catalog_unavailable"
    if stage == "generating_queries":
        return "planner_unavailable"
    if stage == "forming_outfits":
        return "outfit_service_unavailable"
    return "unknown"


def describe_failure(code: str | None, details: dict | None) -> dict:
    code = code if code in FAILURES else "unknown"
    title, message, suggestion = FAILURES[code]
    return {"code": code, "title": title, "message": message, "suggestion": suggestion,
            "kind": "no_matches" if code in NO_MATCHES else "service", "details": safe_details(details)}
