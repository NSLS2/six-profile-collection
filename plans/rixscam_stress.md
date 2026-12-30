# RIXSCAM commissioning stress test

Leave your existing observers running under your account. In the operator account’s initialized SIX IPython, from the checkout root, type:

```ipython
%run stress.py
```

1. Enter the **log directory** containing `ca.jsonl` and `storage.jsonl`, not the detector data directory. The command reads the session label from both journals; they must match. It does not start, stop, or write to either observer. Make sure both observers are healthy and will cover the acquisition window.
2. Press Enter for the displayed trigger timeout, or enter seconds. This changes the wait limit, not exposure or camera timing. Type `y` to take one camera-only trigger and one file-writing trigger. Operator plan logs go in a new private directory under `/var/tmp`.
3. Check the printed pilot file and expected frame count **from your storage account**. The operator command reports the recorded asset path; it does not open the HDF5 file or claim to verify it.
4. Once the file is verified and the camera/writer are idle, enter the additional frame cap to start overnight, or press Enter to finish. The workload is files only, zero added delay, up to eight hours and about 512 frames per staged block. With 16 frames per native trigger that is 32 triggers per block. Exposure, period and frames per trigger stay as configured. Check the listed overnight files from your storage account after close.

If the acquisition stalls, leave the independent observers running. Use the normal SIX interruption procedure. Keep both observer journals and the printed operator plan log directory for diagnosis.
