"""Add the established scoring guidance without touching the frozen outcomes."""
import argparse
import hashlib
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reports import screenshots


CRITERIA = '''<details id="assessment-criteria" open><summary>Критерии оценки и шкала 1–5</summary>
<p>Оцените каждый образ независимо, применительно к исходному запросу и анкете. 2 и 4 — промежуточные баллы между указанными уровнями.</p>
<div style="overflow-x:auto"><table><thead><tr><th>Критерий</th><th>Что оценивать</th><th>1 — низкая</th><th>3 — средняя</th><th>5 — высокая</th></tr></thead><tbody>
<tr><th>Полнота</th><td>Насколько образ содержит все необходимые для сценария элементы одежды и обуви. Учитывайте обязательные категории и возможность носить комплект как целый образ.</td><td>Большинство необходимых элементов отсутствует.</td><td>Основные элементы есть, но комплекту недостаёт важной вещи.</td><td>Все обязательные элементы присутствуют, образ завершён.</td></tr>
<tr><th>Офисная уместность</th><td>Насколько одежда соответствует деловой обстановке, заданному дресс-коду, уровню формальности и ситуации пользователя.</td><td>Комплект явно неуместен в заданной офисной ситуации.</td><td>В целом уместен, но отдельные вещи слишком повседневные или нарядные.</td><td>Весь комплект соответствует ситуации и дресс-коду.</td></tr>
<tr><th>Пожелания и ограничения</th><td>Насколько соблюдены условия исходного запроса: пол пользователя, тип вещей, цвет, материал, сезон, бюджет, исключения и др. Размер учитывайте, если его соответствие или несоответствие параметрам пользователя можно подтвердить. Отсутствие рекомендации фиксируйте отдельно.</td><td>Есть существенное нарушение обязательного условия.</td><td>Большинство проверяемых условий выполнено, но есть отклонение.</td><td>Все проверяемые пожелания и ограничения соблюдены.</td></tr>
<tr><th>Сочетаемость</th><td>Насколько вещи работают вместе: цвета, фактуры, силуэты, пропорции, характер обуви и единый стиль.</td><td>Вещи заметно конфликтуют друг с другом.</td><td>Сочетание приемлемое, но один или несколько элементов выбиваются.</td><td>Вещи гармонично сочетаются и образ выглядит цельным.</td></tr>
<tr><th>Визуальная привлекательность</th><td>Насколько эстетически привлекательным, интересным и аккуратным выглядит комплект по фотографиям, исходя из вашего визуального впечатления.</td><td>Комплект визуально не нравится.</td><td>Приемлемо, но выглядит обыденно или невыразительно.</td><td>Комплект выглядит очень привлекательным и продуманным.</td></tr>
<tr><th>Готовность носить</th><td>Экспертная оценка практической приемлемости комплекта для пользователя в ситуации из запроса. Учитывайте готовность носить комплект без существенных замен исходя из его запроса и анкеты.</td><td>Комплект практически неприемлем для заданного сценария.</td><td>Комплект пригоден после одной или нескольких заметных замен.</td><td>Комплект практически приемлем в предложенном виде.</td></tr>
</tbody></table></div>
<p><strong>Пустой результат.</strong> Отметьте «нет результата», полнота — 1, остальные критерии оставьте пустыми. Если фото или данных недостаточно для оценки отдельного критерия, отметьте это в таблице и оставьте соответствующую оценку пустой.</p>
<p><strong>Неизвестные характеристики.</strong> Отмечайте их в комментарии. Метка продавца в отчёте сама по себе не подтверждает рекомендованный размер. Снижайте балл за размер при подтверждённом отсутствии подходящего размера, а за пол товара — при подтверждённом несоответствии запросу. Унисекс допустим при применимой посадке. Неизвестный пол, состав или размер фиксируйте отдельно.</p>
<p><strong>Цены и фото.</strong> Используйте сохранённую сумму товаров. Полная стоимость с обязательными платежами неизвестна. При необходимости откройте карточку товара по ссылке для рассмотрения фото и характеристик; текущие цена и наличие могли измениться. Не заменяйте сохранённую цену текущей.</p>
</details>'''


def insert_criteria(document):
    if 'id="assessment-criteria"' in document:
        return document
    match = re.search(r'<section id="O\d{2}">', document)
    if match is None:
        raise ValueError("No scenario section in blind HTML")
    return document[:match.start()] + CRITERIA + document[match.start():]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def update(run):
    public = run / "blind_report"
    private = run / "private"
    outcomes = {path: digest(path) for path in private.glob("O*/*/outfits_result.json")}
    ratings = public / "ratings.csv"
    ratings_hash = digest(ratings)
    key_hash = digest(private / "blind_key.json")
    pages = [public / "index.html", *sorted(public.glob("O[0-9][0-9].html"))]
    for path in pages:
        text = path.read_text(encoding="utf-8")
        updated = insert_criteria(text)
        if updated != text:
            path.write_text(updated, encoding="utf-8")
    screenshots(run)
    assert ratings_hash == digest(ratings) and key_hash == digest(private / "blind_key.json")
    assert all(digest(path) == value for path, value in outcomes.items())
    shutil.make_archive(str(run / "blind_report"), "zip", root_dir=public)
    print(f"Updated {len(pages)} blind pages; ratings, blind key and outfit hashes unchanged")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    update(parser.parse_args().run.resolve())
