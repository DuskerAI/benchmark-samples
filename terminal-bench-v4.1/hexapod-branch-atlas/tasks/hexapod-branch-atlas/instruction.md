Our six-leg inspection stage needs a new motion compiler. Each view can be taken through several ports. You have a small shared trim budget and two adjustable settling times. A route that clears the probes can still overheat a jack or leave the crown ringing. The same program must work under every supplied calibration.

Write `/app/output/atlas.py` to read one JSON order from stdin and print one complete program with the ports, corrections and hold times. Use the SolidCraft model `/app/merlin.step`. See `/app/STATION.md` for the operating rules, JSON format and runtime limits, and `/app/practice/` for examples.

Every order must pass, including the motion between stops. If you can't meet every limit, still return your best complete program so each physical check can run.
