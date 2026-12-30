#!/usr/bin/env bash
# Run inside the SIX terminal Pixi environment, from the checkout root.
set -eu
if [[ $# != 1 || $1 != /* ]]; then
    echo 'Usage: rixscam-observe.sh /absolute/detector-data-directory' >&2
    exit 2
fi
umask 077
local_dir=$(mktemp -d /var/tmp/rixscam.XXXXXXXX)
session=${local_dir##*/}
printf 'In SIX IPython (sets paths only):\nfrom pathlib import Path\nsession = "%s"; local = Path("%s")\n' "$session" "$local_dir"
python -m scripts.rixscam_watch --session "$session" --log "$local_dir/ca.jsonl" --hours 9 &
ca=$!
python -m scripts.rixscam_storage probe --session "$session" --log "$local_dir/storage.jsonl" --data-dir "$1" --duration 32400 &
storage=$!
trap 'kill -TERM "$ca" "$storage" 2>/dev/null || :; wait || :' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
wait -n
