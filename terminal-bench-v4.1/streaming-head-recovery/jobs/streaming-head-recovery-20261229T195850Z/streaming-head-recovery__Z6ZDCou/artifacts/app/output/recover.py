"""Larkspur calibration recovery. One independent device per process."""
import json
import sys


def main():
    request = json.load(sys.stdin)
    family = request['family']
    if family == 'duplex':
        from duplex import predict
    elif family == 'attention':
        from attention import predict
    elif family == 'volterra':
        from volterra import predict
    elif family == 'polyphase':
        from polyphase import predict
    else:
        raise ValueError('invalid device family')
    scores = predict(request['calibration'], request['probes'])
    json.dump(scores, sys.stdout, allow_nan=False)
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()
