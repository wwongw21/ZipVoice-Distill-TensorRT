# ZipVoice-Distill-TensorRT quick start

Run from the repository root with Python 3.12 on Linux or WSL.

```sh
python -m unittest discover -s tests -p test_native_control.py
```

The controller now rejects strings such as "false" for boolean settings and checks the startup deadline against the engine build timeout. With a configured host, run python zipvoice_native_control.py --action check < NativeConfig.json to validate the profile without creating state or starting the GUI.

Use absolute Linux paths or paths starting with `~/`. The controller checks that profile folders stay distinct after resolving aliases. Enter the port as an integer and timeouts as numbers in JSON.

If the GUI exits with children or native sockets still active, the controller keeps the ownership record and blocks a restart. Inspect the profile with Native Status.cmd and retry after the resources close.

## Verification

26 controller tests passed with temporary profiles and a loopback stand-in for the GUI.

## Limits

The example profile needs local paths. A successful profile check leaves ready false. TensorRT inference and Windows launch remain untested.
