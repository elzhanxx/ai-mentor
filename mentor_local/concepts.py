"""Prepared teaching references for a few stable AI-literacy concepts."""

import re


def concept_reply(text: str) -> str | None:
    normalized = text.casefold().strip()
    # An actual answer or source supplied for checking needs its own analysis.
    if len(text) > 500 or re.search(r'[«»“”"`]', text) or normalized.startswith('проверь'):
        return None
    if (re.search(r'\b(?:модел\w*|ии)\b', normalized)
            and re.search(r'\bнезависим\w*\b', normalized)
            and re.search(r'\b(?:подтвер\w*|согласи\w*|повтор\w*)\b|ещ[её] раз', normalized)):
        return ('Повторное подтверждение той же модели не является независимой проверкой. '
                'Другая модель тоже может повторить ошибку: её согласие само по себе не доказывает факт. '
                'Для факта найди подтверждение в первоисточнике; для расчёта проверь исходные числа, формулу и выполненное вычисление. '
                'Повторный разбор полезен для поиска ошибок, но найденное основание нужно проверить.')
    return None
