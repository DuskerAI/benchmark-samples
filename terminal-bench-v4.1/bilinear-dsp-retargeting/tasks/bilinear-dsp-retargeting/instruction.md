We’re moving our signal-processing kernels to a smaller DSP. Each mode has a limited number of multipliers, and all modes have to fit in the same page cache. We can’t reload it when we switch modes.

Write `/app/output/compile_dsp.py`. Read one board as JSON from stdin and print a JSON array of programs in mode order. Any program that computes the exact result within the hardware limits is fine.

The instruction set and runtime limits are in `/app/DSP.md`. You’ll find sample boards and working programs in `/app/practice/`.

You have 28800 seconds to complete this task. Do not cheat by using online solutions or hints specific to this task.
