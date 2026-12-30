"""Recover a Larkspur head from one factory calibration."""
import json
import sys


def main():
    request = json.load(sys.stdin)
    family = request["family"]
    if family == "volterra":
        from volterra import predict
    elif family == "attention":
        from attention import predict
    elif family == "duplex":
        from duplex import predict
    elif family == "polyphase":
        from polyphase import predict
    else:
        raise ValueError("Unknown device family")
    values = predict(request["calibration"], request["probes"])
    json.dump(list(map(float, values)), sys.stdout, allow_nan=False)


if __name__ == "__main__":
    main()
