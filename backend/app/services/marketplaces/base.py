from abc import ABC, abstractmethod


class MarketplaceService(ABC):

    @abstractmethod
    async def search_products(
        self,
        search_query: str,
        page: int = 1,
        price_from: float | None = None,
        price_to: float | None = None,
        fallback_category: str | None = None,
        target_size: str | None = None,
        target_gender: str | None = None,
        gender_source: str | None = None,
        target_season: str | None = None,
        diversity_enabled: bool = False,
        diversity_eligibility=None,
        candidate_limit: int | None = None,
        verify_colors: bool = False,
        single_page: bool = False,
    ) -> list[dict]:
        """
        Ищет товары на маркетплейсе.

        Возвращает товары в едином формате приложения.
        """
        raise NotImplementedError
