# ZipVoice-Distill-TensorRT quick start

Run from the repository root with Python 3.12 on Linux or WSL.

```sh
python -m unittest discover -s tests -p test_native_control.py
```

The controller now rejects strings such as "false" for boolean settings and checks the startup deadline against the engine build timeout. With a configured host, run python zipvoice_native_control.py --action check < NativeConfig.json to validate the profile without creating state or starting the GUI.

## Verification

20 controller tests passed with temporary profiles and a loopback stand-in for the GUI.

## Limits

The example profile needs local paths. A successful profile check leaves ready false. TensorRT inference and Windows launch remain untested.
