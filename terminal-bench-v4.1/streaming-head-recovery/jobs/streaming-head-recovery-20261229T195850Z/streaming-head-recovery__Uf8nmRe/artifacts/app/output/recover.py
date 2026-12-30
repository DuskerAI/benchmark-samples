"""Reconstruct one Larkspur response law from factory measurements."""
import json
import sys


def main():
    request = json.load(sys.stdin)
    if not request['probes']:
        print('[]')
        return
    family = request['family']
    if family == 'volterra':
        from volterra import predict
    elif family == 'attention':
        from attention import predict
    elif family == 'polyphase':
        from polyphase import predict
    elif family == 'duplex':
        from duplex import predict
    result = predict(request['calibration'], request['probes'])
    json.dump([float(score) for score in result], sys.stdout, allow_nan=False)
    print()


if __name__ == '__main__':
    main()
