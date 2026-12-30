import importlib
import json
import sys


def main():
    node = json.load(sys.stdin)
    family = node['family']
    if family not in ('duplex', 'volterra', 'polyphase', 'attention'):
        raise ValueError(f'unsupported product line {family}')
    head = importlib.import_module(family)
    scores = head.predict(node['calibration'], node['probes'])
    json.dump(scores, sys.stdout, allow_nan=False)


if __name__ == '__main__':
    main()
