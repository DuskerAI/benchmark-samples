"""Larkspur stream predictor."""
import sys
import json


def main():
    request = json.load(sys.stdin)
    if not request["probes"]:
        sys.stdout.write("[]")
        return
    family = request["family"]
    if family == "volterra":
        import volterra as device
    elif family == "attention":
        import attention as device
    elif family == "duplex":
        import duplex as device
    elif family == "polyphase":
        import polyphase as device
    scores = device.solve(request["calibration"], request["probes"])
    json.dump(list(map(float,scores)),sys.stdout,allow_nan=False)


if __name__=="__main__":
    main()
