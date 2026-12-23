"""Versioned, optional stylistic guidance shared by all search planners."""
import json
from pathlib import Path
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Technique(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(pattern=r'^ST-\d{2,}$')
    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    applicability: str = Field(min_length=1)
    limitations: str = Field(min_length=1)
    examples: list[str] = Field(min_length=1)
    active: bool


class TechniqueBank(BaseModel):
    model_config = ConfigDict(extra='forbid')
    version: str = Field(min_length=1)
    techniques: list[Technique]

    @model_validator(mode='after')
    def unique_ids(self):
        if len({t.id for t in self.techniques}) != len(self.techniques):
            raise ValueError('Duplicate technique ID')
        return self


def load_techniques(path: Path) -> TechniqueBank:
    return TechniqueBank.model_validate_json(path.read_text(encoding='utf8'))


def technique_context(bank: TechniqueBank) -> str:
    active = [t.model_dump(exclude={'active'}) for t in bank.techniques if t.active]
    return ('\n\nБанк стилистических приёмов версии ' + bank.version + '. '
            'Это мягкие рекомендации. Выбирай подходящие приёмы с учётом повода, сезона, '
            'анкеты, бюджета и предпочтений. Не применяй все сразу и не добавляй лишнюю вещь ради приёма. '
            'Явные ограничения пользователя имеют приоритет.\n' + json.dumps(active, ensure_ascii=False))
