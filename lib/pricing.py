import re


def listing_price(item) -> int:
    value = item.raw_price or item.price
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if type(value) is not int or value <= 0:
        raise ValueError('Playerok не вернул исходную цену объявления.')
    return value


def quoted_price(original: int, entry: str) -> int:
    value = entry.strip().replace('−', '-')
    if re.fullmatch(r'-?[0-9]{1,2}%', value):
        discount = abs(int(value[:-1]))
        if not 1 <= discount <= 99:
            raise ValueError('Введите скидку от 1% до 99%.')
        result = max(1, (original * (100 - discount) + 50) // 100)
    elif re.fullmatch(r'[0-9]{1,10}', value):
        result = int(value)
    else:
        raise ValueError('Введите целую цену в рублях, например 850, или скидку, например -15%.')
    if not 1 <= result <= 2147483647:
        raise ValueError('Цена должна быть от 1 до 2 147 483 647 ₽.')
    if result == original:
        raise ValueError('Получилась прежняя цена. Выберите другую сумму или скидку.')
    return result
