# RIXSCAM commissioning stress test

Leave your existing observers running under your account. In the operator account’s initialized SIX IPython, from the checkout root, type:

```ipython
%run stress.py
```

1. Enter the **log directory** containing `ca.jsonl` and `storage.jsonl`, not the detector data directory. The command reads the session label from both journals; they must match. It does not start, stop, or write to either observer. Make sure both observers are healthy and will cover the acquisition window.
2. Press Enter for the displayed trigger timeout, or enter seconds. This changes the wait limit, not exposure or camera timing. Type `y` to take one camera-only trigger and one file-writing trigger. Operator plan logs go in a new private directory under `/var/tmp`.
3. Check the printed pilot file and expected frame count **from your storage account**. The operator command reports the recorded asset path; it does not open the HDF5 file or claim to verify it.
4. Once the file is verified and camera/writer are idle, choose **1** to start the macro-style test: 30 ordinary count scans of 60 triggers at 2 s exposure. This changes and then restores the exposure, not beamline positions or shutter settings. `macro.jsonl` logs scan UIDs, primary event counts, asset paths and expected frame counts for your storage account. After acquisition the command flushes Tiled and checks raw primary event counts without loading images. Ordinary count scans use their normal trigger waits, not the pilot timeout.
5. Alternatively choose **2** and enter an additional frame cap for sustained overnight acquisition: files only, zero added delay, up to eight hours and about 512 frames per staged block. Exposure, period and frames per trigger stay as configured. Press Enter at the choice to finish without another run.

If the acquisition stalls, leave the independent observers running. Use the normal SIX interruption procedure. Keep both observer journals and the printed operator plan log directory for diagnosis.
