"""Predict a single Larkspur calibration's probes."""
import json
import sys


def main():
    request = json.load(sys.stdin)
    if not request["probes"]:
        json.dump([], sys.stdout)
        return
    family = request["family"]
    if family == "duplex":
        from duplex import solve
    elif family == "attention":
        from attention import solve
    elif family == "volterra":
        from volterra import solve
    elif family == "polyphase":
        from polyphase import solve
    else:
        raise ValueError("Unknown family")
    scores = solve(request["calibration"], request["probes"])
    json.dump(scores, sys.stdout, allow_nan=False)


if __name__ == "__main__":
    main()
