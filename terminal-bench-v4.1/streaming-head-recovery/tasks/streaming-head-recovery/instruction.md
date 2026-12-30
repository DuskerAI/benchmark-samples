We lost the model checkpoints for four types of Larkspur devices. We still have the factory calibration readings. Can you use them to predict what each device would output on new streams?

Write `/app/output/recover.py`. It should read one device’s calibration and probes as JSON from stdin and print a JSON array of scores in probe order. We care about the predictions, not whether you recover the original weights.

See `/app/factory/DEPLOYMENT.md` for the interface and accuracy requirements. The same directory has a spec and a worked example for each device family.

You have 28800 seconds to complete this task. Do not cheat by using online solutions or hints specific to this task.
