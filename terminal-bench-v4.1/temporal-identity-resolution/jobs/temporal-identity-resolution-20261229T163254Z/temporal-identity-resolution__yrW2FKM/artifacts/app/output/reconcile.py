"""Single-request entry point."""
import gc
import json
import sys
import time


def audit(data):
    from ledger import District, publications
    district = District(data)
    original = [district.snapshot(data[label], slack)
                for label, slack in zip(('left', 'right'), data['slack'])]
    answer = publications(district, original)
    gc.collect()
    if 'review' in data:
        from review import review
        answer['review'] = review(original[1], data['review'])
        gc.collect()
    if 'futures' in data:
        futures = [district.snapshot(f['through'], f['slack'], f['log'])
                   for f in data['futures']]
        if 'reserve' in data:
            from reserve import reserve
            answer['reserve'] = reserve(futures, data['reserve'])
            gc.collect()
        if 'hearing' in data:
            from hearing import hearing
            answer.update(hearing(futures, data['hearing'], data.get('pool')))
    return answer


def main():
    start = time.monotonic()
    sys.setrecursionlimit(100000)
    sys.set_int_max_str_digits(0)
    data = json.load(sys.stdin.buffer)
    if 'desk' in data:
        from field import field
        response = field(data, start)
    else:
        response = audit(data)
    print(json.dumps(response, separators=(',', ':')))


if __name__ == '__main__':
    main()
