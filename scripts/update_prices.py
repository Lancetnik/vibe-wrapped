"""Run python -m scripts.update_prices api.json with a downloaded models.dev snapshot."""
import argparse
import base64
import json
import math
import zlib
from datetime import datetime, timezone
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / 'wrapped.py'
START = '# BEGIN generated models.dev prices\n'
END = '# END generated models.dev prices\n'


def rates(cost):
    prices = {k: cost[k] for k in ('input', 'output', 'cache_read', 'cache_write', 'reasoning') if k in cost}
    if not {'input', 'output'} <= prices.keys() or not all(
            type(n) in (float, int) and math.isfinite(n) and n >= 0 for n in prices.values()):
        raise ValueError(f'Invalid text rates: {prices}')
    return prices


def catalog(data):
    result = {}
    for provider, info in data.items():
        for model, spec in info['models'].items():
            cost = spec.get('cost')
            modes = spec.get('modalities', {})
            if not cost or any('text' not in modes.get(k, []) for k in ('input', 'output')):
                continue
            base = rates(cost)
            if not (base['input'] or base['output']):
                continue
            tiers = {}
            for entry in cost.get('tiers', []):
                tier = entry['tier']
                if tier['type'] != 'context' or type(tier['size']) is not int or tier['size'] <= 0:
                    raise ValueError(f'Invalid context tier: {tier}')
                tiers[tier['size']] = rates(entry)
            # The legacy field can duplicate a tier with a different actual threshold.
            if not tiers and cost.get('context_over_200k'):
                tiers[200000] = rates(cost['context_over_200k'])
            if tiers:
                base['tiers'] = [[limit, tiers[limit]] for limit in sorted(tiers)]
            result.setdefault(provider, {})[model] = base
    return result


def compare(prices, direct_rates):
    """Audit the base and long-context tables even for models absent from a local history."""
    missing, changed = [], []
    for model, rates in direct_rates.items():
        claude = model.startswith('claude-')
        price = prices['anthropic' if claude else 'openai'].get(model)
        if not price:
            missing.append(model)
            continue
        expected = []
        for i, (fresh, cached, output) in enumerate(rates):
            expected.append(((100000 if claude else 272000) if i else 0,
                             fresh, cached, output, fresh * 1.25 if claude else None, output))
        actual = [(limit, r['input'], r.get('cache_read', r['input']), r['output'],
                   r.get('cache_write') if claude else None, r.get('reasoning', r['output']))
                  for limit, r in [(0, price), *price.get('tiers', [])]]
        if actual != expected:
            changed.append(model)
    print(f"\nMatching direct rates: {len(direct_rates) - len(missing) - len(changed)}/{len(direct_rates)}")
    print("\nDifferent rates:", ', '.join(changed) or 'none')
    print("\nMissing direct rates:", ', '.join(missing) or 'none')


def describe_changes(old, new):
    """Make price changes reviewable without decoding a compressed patch."""
    changes = []
    for provider in sorted(old.keys() | new.keys()):
        before, after = old.get(provider, {}), new.get(provider, {})
        for model in sorted(before.keys() | after.keys()):
            if before.get(model) != after.get(model):
                changes.append([provider, model, before.get(model), after.get(model)])
    print(f'\nChanged provider/model pairs: {len(changes)}')
    if changes:
        print('\nFirst 100 changes (provider, model, previous rates, new rates)\n')
        for entry in changes[:100]:
            print('    ' + json.dumps(entry, sort_keys=True))


def main():
    import wrapped

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    prices = catalog(json.loads(parser.parse_args().snapshot.read_bytes()))
    count = sum(map(len, prices.values()))
    if count < 8000 or not {'anthropic', 'openai', 'google', 'openrouter'} <= prices.keys():
        raise ValueError('Incomplete models.dev snapshot')
    print(f'{count} text prices across {len(prices)} providers')
    compare(prices, wrapped.RATES)
    previous = wrapped.price_catalog()
    describe_changes(previous, prices)
    if prices == previous:
        return
    data = json.dumps(prices, sort_keys=True, separators=(',', ':')).encode()
    encoded = base64.encodebytes(zlib.compress(data, 9)).decode('ascii')
    before, old = SCRIPT.read_text(encoding='utf-8').split(START)
    _, after = old.split(END)
    today = datetime.now(timezone.utc).date()
    block = f"MODELS_DEV_DATE = '{today}'\nMODELS_DEV_DATA = b'''\n{encoded}'''\n"
    SCRIPT.write_text(before + START + block + END + after, encoding='utf-8')


if __name__ == '__main__':
    main()
