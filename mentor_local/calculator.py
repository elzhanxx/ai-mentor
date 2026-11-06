"""Bounded arithmetic only: no eval, names, functions, files or shell access."""

from __future__ import annotations

import ast
import re
from decimal import Decimal, DecimalException, localcontext
from fractions import Fraction


CALCULATOR_TOOL = {
    'type': 'function',
    'function': {
        'name': 'calculator',
        'description': 'Точный локальный расчёт арифметики. Для сумм, процентов и проверки числового ответа вызывай этот инструмент, а не угадывай итог.',
        'parameters': {
            'type': 'object',
            'properties': {'expression': {'type': 'string', 'description': 'Выражение с числами, скобками и + - * /. Например 1200+800+600 или 900*14*0.9. Десятичный разделитель — точка.'}},
            'required': ['expression'],
            'additionalProperties': False,
        },
    },
}


def calculate(expression: str) -> str:
    if not isinstance(expression, str) or not expression.strip() or len(expression) > 240:
        raise ValueError('Для расчёта нужно выражение длиной до 240 символов.')
    expression = expression.strip().replace('−', '-').replace('×', '*').replace('÷', '/')
    try:
        tree = ast.parse(expression, mode='eval')
    except (SyntaxError, RecursionError) as error:
        raise ValueError('Нужно арифметическое выражение: числа, скобки и + - * /.') from error
    if sum(1 for _ in ast.walk(tree)) > 128:
        raise ValueError('Слишком сложное выражение. Раздели расчёт на шаги.')

    def visit(node, depth=0):
        if depth > 16:
            raise ValueError('Слишком много вложенных скобок.')
        if isinstance(node, ast.Expression):
            result = visit(node.body, depth + 1)
        elif isinstance(node, ast.Constant) and type(node.value) in (int, float):
            literal = ast.get_source_segment(expression, node)
            if not literal or len(literal) > 30:
                raise ValueError('Слишком длинное число.')
            number = Decimal(literal.replace('_', ''))
            if not number.is_finite() or abs(number.as_tuple().exponent) > 64:
                raise ValueError('Слишком большой порядок числа.')
            result = Fraction(number)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            result = visit(node.operand, depth + 1)
            if isinstance(node.op, ast.USub):
                result = -result
        elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            left, right = visit(node.left, depth + 1), visit(node.right, depth + 1)
            if isinstance(node.op, ast.Add):
                result = left + right
            elif isinstance(node.op, ast.Sub):
                result = left - right
            elif isinstance(node.op, ast.Mult):
                result = left * right
            else:
                result = left / right
        else:
            raise ValueError('Доступны только числа, скобки и + - * /. Другие операции не выполняются.')
        if abs(result) > 10**24 or max(result.numerator.bit_length(), result.denominator.bit_length()) > 256:
            raise ValueError('Результат выходит за допустимый диапазон.')
        return result

    try:
        value = visit(tree)
        denominator = value.denominator
        for factor in (2, 5):
            while denominator % factor == 0:
                denominator //= factor
        with localcontext() as context:
            context.prec = 200 if denominator == 1 else 32
            answer = format(Decimal(value.numerator) / Decimal(value.denominator), 'f')
        if denominator != 1:
            return f'{value.numerator}/{value.denominator} (приблизительно {answer})'
    except (DecimalException, ZeroDivisionError) as error:
        raise ValueError('Не удалось выполнить расчёт: проверь числа и деление на ноль.') from error
    if '.' in answer:
        answer = answer.rstrip('0').rstrip('.')
    return '0' if value == 0 else answer


def execute_calculator_call(call: dict) -> dict:
    if not isinstance(call, dict) or not isinstance(call.get('function'), dict):
        raise ValueError('Некорректный вызов калькулятора.')
    function = call['function']
    if function.get('name') != 'calculator':
        raise ValueError('Модель запросила недоступный инструмент. Доступен только calculator.')
    arguments = function.get('arguments')
    if not isinstance(arguments, dict) or set(arguments) != {'expression'}:
        raise ValueError('Калькулятор принимает только строку expression.')
    expression = arguments['expression']
    return {'expression': expression, 'result': calculate(expression), 'method': 'local_calculator'}


def arithmetic_detection_text(text: str) -> str:
    """Hide common non-arithmetic literals before inferring a calculation."""
    text = text.casefold().replace('−', '-').replace('×', '*').replace('÷', '/')
    text = re.sub(r'\b\d{4}([-./])\d{1,2}\1\d{1,2}\b', 'ДАТА', text)
    text = re.sub(r'\b\d{1,2}([-./])\d{1,2}\1\d{4}\b', 'ДАТА', text)
    text = re.sub(r'\b\d{1,2}([./])\d{1,2}\1\d{2}\b', 'ДАТА', text)
    text = re.sub(r'\b\d{1,2}:\d{2}(?::\d{2})?\b', 'ВРЕМЯ', text)

    phone_label = bool(re.search(r'\b(?:телефон\w*|номер)\b', text))

    def phone(match):
        value = match.group()
        formatted = bool(re.search(r'[ ()-]', value))
        return 'ТЕЛЕФОН' if len(re.findall(r'\d', value)) >= 10 and (phone_label or formatted) else value

    text = re.sub(r'(?<!\w)\+\d[\d ()-]{7,}\d\b', phone, text)
    if phone_label:
        text = re.sub(r'(?<!\d)(?:[78][ -]?)?\(?\d{3}\)?[ -]?\d{3}[ -]?\d{2}[ -]?\d{2}(?!\d)', 'ТЕЛЕФОН', text)
    return text


def explicit_calculation_checks(text: str) -> list[dict]:
    """Precheck unambiguous written expressions; leave word problems to the model.

    Never infer a formula from arbitrary dates, prices or a list of figures.
    The one supported prose case is an explicitly labelled list of addends.
    This avoids a model round-trip for clear checks, without guessing discounts.
    """
    normalized = arithmetic_detection_text(text.strip())
    if not normalized.startswith(('проверь', 'посчитай', 'рассчитай', 'вычисли')):
        return []
    # Never mark a fragment of a richer expression as a completed check.
    # These cases still go through the model's explicit calculator tool call.
    if re.search(r'[()\[\]{}%^√·⋅&|]|\*\*|//|\bпроцент\w*', normalized):
        return []
    normalized = re.sub(r'\b\d{4}[-./]\d{1,2}[-./]\d{1,2}\b', 'ДАТА', normalized)
    normalized = re.sub(r'\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b', 'ДАТА', normalized)
    normalized = re.sub(r'(?<=\d)[ \u00a0\u202f](?=\d{3}(?:\D|$))', '', normalized)
    number = r'\d+(?:[.,]\d+)?'
    formula = rf'(?<![\w.,(+*/-])[-+]?{number}(?:\s*[+*/-]\s*[-+]?{number})+(?![\w.,)+*/-])'
    expressions = []
    for match in re.finditer(formula, normalized):
        # A unit, word or unsupported operator may still belong to the last
        # operand. Do not trim that tail and turn a word problem into a sum.
        tail = normalized[match.end():].lstrip()
        if tail and tail[0] not in '=.,;!?«»\"':
            continue
        expressions.append(match.group().replace(',', '.'))
    if not expressions:
        # Commas in this syntax separate integer addends; decimal prose is not inferred.
        addends = re.search(
            r'\b(?:расходы|платежи|слагаемые|числа)\s*[:—]?\s*'
            r'(\d+(?:(?:\s*[,;]\s+|\s+и\s+)\d+){1,8})(?![.,]\d)'
            r'(?=\s*(?:[.!?«»\"](?:\s|$)|[,;]?\s*(?:итог|сумма)\b|$))',
            normalized,
        )
        if addends:
            expressions = ['+'.join(re.findall(r'\d+', addends.group(1)))]
    checked = []
    for expression in dict.fromkeys(expressions):
        if len(checked) >= 3:
            break
        try:
            checked.append(execute_calculator_call({'function': {
                'name': 'calculator', 'arguments': {'expression': expression},
            }}))
        except ValueError:
            # A malformed/unsupported expression has not been verified.
            continue
    return checked
