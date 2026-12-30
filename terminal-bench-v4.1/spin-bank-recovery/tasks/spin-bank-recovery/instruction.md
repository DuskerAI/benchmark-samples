We lost the RF waveforms for our spin spectrometer. The archive still has each shot’s longitudinal scan and the in-phase overlap between neighboring shots. Can you rebuild the pulse banks without tripping the amplifier when the sequence repeats?

Write `/app/output/recover.py` to read a bank on stdin and return the waveforms on stdout. See `/app/BENCH.md` and the examples in `/app/practice/`. Any waveforms that reproduce the scans and stay within both drive limits on every new bank are fine.
