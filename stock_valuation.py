"""Independent, snapshotted valuation groups; WB categories only project their costs."""
from collections import defaultdict
from decimal import Decimal as D
from hashlib import sha256
import json

METHOD = 'group-order-sst-v1'
ZERO = D(0)


def snapshot(epoch, previous):
    """Keep the accepted valuation identity, never derive it from a new WB category."""
    from fc_format import GENDER
    previous_valuation = previous.get('qa', {}).get('valuation')
    old = previous_valuation['groups_by_article'] if previous_valuation else previous['mapping']
    by_nm = defaultdict(set)
    for article, item in previous['catalog'].items():
        if article in old:
            path = old[article]
            for nm in item['nm_ids']:
                by_nm[nm].add((path[0], GENDER.get(path[1], path[1]), path[2]))
    groups, products, missing = {}, {}, []
    for article, attrs in epoch['mapping'].items():
        ids = epoch['catalog'].get(article, {}).get('nm_ids', [])
        options = set().union(*(by_nm[n] for n in ids))
        if article in old:
            path = old[article]
            options.add((path[0], GENDER.get(path[1], path[1]), path[2]))
        if len(options) != 1:
            missing.append(article)
            continue
        path = list(next(iter(options)))
        groups[article] = path
        for nm in ids:
            product = {'wb_type': attrs[2], 'valuation_group': path[2], 'valuation_path': path}
            if nm in products and products[nm] != product:
                raise ValueError('Конфликт независимых атрибутов оценки nmID ' + nm)
            products[nm] = product
    if missing:
        raise ValueError('Нет однозначной прежней группы оценки: ' + ', '.join(sorted(missing)[:20]))
    result = {'format': 1, 'method': METHOD, 'groups_by_article': groups, 'products_by_nm': products,
              'basis_from': previous['from'], 'basis_through': previous['through']}
    result['sha256'] = sha256(json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return result


def validate(value):
    if value.get('format') != 1 or value.get('method') != METHOD:
        raise ValueError('Некорректная версия независимой оценки запаса')
    raw = {k: v for k, v in value.items() if k != 'sha256'}
    digest = sha256(json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    if digest != value.get('sha256'):
        raise ValueError('Нарушена целостность групп оценки')
    for path in value['groups_by_article'].values():
        if not isinstance(path, list) or len(path) != 3 or not all(isinstance(v, str) for v in path):
            raise ValueError('Некорректная группа оценки')


def context(model, a, b):
    origin = getattr(model, '_valuation_origin', model)
    source = origin.for_period(a, b)
    return origin, source, source.source_qa.get('valuation')


def project(model, a, b, through, schemes=None, matches=lambda _: True):
    """Price full original groups; then select/project quantities, including UID views."""
    from model import STOCK, ratio
    origin, source, spec = context(model, a, b)
    if not spec:
        return None
    # Origin is an immutable accepted fact view, not a filtered/UID projection.
    cache = getattr(origin, '_valuation_cache', None)
    if cache is None:
        cache = origin._valuation_cache = {}
    stocks = {k: source.get(a, b, k, through) for k in STOCK}
    if schemes is None:
        schemes = STOCK if all(stocks[k] is not None for k in STOCK) else ('fbw_stock',)
    schemes = tuple(schemes)
    if any(stocks[k] is None for k in schemes):
        return {}
    key = a, b, through, schemes, spec['sha256']
    if key not in cache:
        orders = source.get(a, b, 'funnel_orders_rub')
        ordered = source.get(a, b, 'funnel_orders_qty')
        groups = spec['groups_by_article']
        money, units = defaultdict(D), defaultdict(D)
        if orders is not None and ordered is not None:
            for article in set(orders) | set(ordered):
                if article not in groups:
                    if orders.get(article, ZERO) or ordered.get(article, ZERO):
                        raise ValueError('Нет группы оценки заказов: ' + article)
                    continue
                path = tuple(groups[article])
                money[path] += orders.get(article, ZERO)
                units[path] += ordered.get(article, ZERO)
        quantities = defaultdict(D)
        for scheme in schemes:
            for article, qty in stocks[scheme].items():
                quantities[article] += qty
        allocations = {}
        for article, qty in quantities.items():
            if article not in groups:
                if qty:
                    raise ValueError('Нет группы оценки остатка: ' + article)
                allocations[article] = (ZERO, ZERO, False)
                continue
            path = tuple(groups[article])
            price = money[path] / units[path] if orders is not None and ordered is not None and units[path] else None
            allocations[article] = (qty, qty * price if price is not None else ZERO, price is not None)
        cache[key] = allocations
    allocations = cache[key]
    # Only the selected view's stock keys are projected. Its order filter must not re-price a group.
    selected = {k: model.get(a, b, k, through) for k in schemes}
    if any(v is None for v in selected.values()):
        return {}
    ids = set().union(*(v.keys() for v in selected.values()))
    uid_articles = getattr(model, '_valuation_articles', {})
    totals = defaultdict(lambda: [ZERO, ZERO, ZERO, False])
    totals[()]  # An available empty selection is zero stock, not an unavailable snapshot.
    for identity in ids:
        path = model.attributes(identity)
        if not matches(path):
            continue
        articles = uid_articles.get(identity, (identity,))
        for article in articles:
            qty, value, priced = allocations.get(article, (ZERO, ZERO, False))
            for n in range(4):
                row = totals[path[:n]]
                row[0] += qty
                row[1] += value
                if priced:
                    row[2] += qty
                    row[3] = row[3] or qty != ZERO
    result = {}
    for path, (qty, value, known, priced) in totals.items():
        result[path] = {'stock_value': value if priced or qty == ZERO else None,
                        'stock_price_coverage': ratio(known, qty),
                        'valuation_known_qty': known, 'valuation_units': qty}
    return result


def apply(model, result, period, through, matches):
    from model import ratio
    projection = project(model, *period, through, matches=matches)
    if projection is None:
        return False
    total = projection.get((), {}).get('stock_value')
    for path, row in result.items():
        values = projection.get(path, {'stock_value': ZERO if projection else None,
                                      'stock_price_coverage': None,
                                      'valuation_known_qty': ZERO, 'valuation_units': ZERO})
        row.update(values)
        row['stock_value_share'] = ratio(row['stock_value'], total)
    return True
