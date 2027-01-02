#!/usr/bin/env bash
# Run on the simulation server, from the frozen checkout.
set -euo pipefail
umask 077
: "${ROBOTWIN_ROOT:?}" "${ROBOTWIN_PYTHON:?}" "${OPENPI_PYTHON:?}" "${PI_CHECKPOINT:?}"
: "${SAM3_PYTHON:?}" "${SAM3_CHECKPOINT:?}" "${COHORT:?}" "${FREEZE:?}"
sha256sum --check --quiet "$FREEZE"
mkdir -p "$COHORT"
exec 9>"$COHORT/queue.lock"
flock -n 9 || exit 2
export CUDA_DEVICE_ORDER=PCI_BUS_ID OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1
export JAX_PLATFORMS=cpu HF_HUB_OFFLINE=1
unset PYTHONPATH

idle() {
  local apps free
  apps=$(nvidia-smi -i "$1" --query-compute-apps=pid --format=csv,noheader) || return 1
  free=$(nvidia-smi -i "$1" --query-gpu=memory.free --format=csv,noheader,nounits) || return 1
  [[ -z $apps && $free =~ ^[0-9]+$ && $free -gt 22000 ]]
}

choose_card() {
  local gpu sample
  local cards=${PILOT_GPUS:-$(nvidia-smi --query-gpu=index --format=csv,noheader)}
  while [[ ! -e "$COHORT/STOP" ]]; do
    for gpu in $cards; do
      [[ $gpu =~ ^[0-9]+$ ]] || return 2
      for ((sample=0; sample<=12; sample++)); do
        [[ ! -e "$COHORT/STOP" ]] || return 3
        idle "$gpu" || break
        if ((sample == 12)); then
          printf '%s\n' "$gpu"
          return
        fi
        sleep 5
      done
    done
    sleep 30
  done
  return 3
}

run_arm() {
  local pair=$1 arm=$2 job="$COHORT/$1/$2" gpu
  [[ ! -e "$COHORT/STOP" ]] || return 3
  if [[ ! -e "$job/outcome.json" ]]; then
    [[ ! -e "$job" ]] || { echo "Unclosed first attempt $pair/$arm"; return 4; }
    gpu=$(choose_card)
    echo "$(date -Is) starting $pair/$arm on GPU $gpu"
    CUDA_VISIBLE_DEVICES=$gpu nice -n 15 "$ROBOTWIN_PYTHON" -m experiments.grasp_recovery.pilot \
      --pair "$pair" --arm "$arm" --out "$COHORT" --checkpoint "$PI_CHECKPOINT" \
      > "$COHORT/$pair-$arm.log" 2>&1 || echo "$(date -Is) process exited early for $pair/$arm"
  fi
  "$ROBOTWIN_PYTHON" -m experiments.grasp_recovery.score "$COHORT" --clips > "$COHORT/score.tmp"
  mv "$COHORT/score.tmp" "$COHORT/score.json"
  "$ROBOTWIN_PYTHON" - "$COHORT/score.json" "$pair" "$arm" <<'PY'
import json, sys
with open(sys.argv[1]) as stream:
    score = json.load(stream)
pair = score["pairs"][sys.argv[2]]
arm = pair[sys.argv[3]]
print(sys.argv[2:], arm["status"], arm["success"], pair["prefix"], flush=True)
if arm["status"] != "native_terminal":
    raise SystemExit("Inspect interrupted attempt before continuing")
if "A" in pair and "B" in pair and pair["A"]["success"] and not pair["B"]["success"]:
    raise SystemExit("Stop expansion and inspect loss of a baseline success")
PY
}

while read -r pair first second; do
  run_arm "$pair" "$first"
  run_arm "$pair" "$second"
done < <("$ROBOTWIN_PYTHON" -c 'from experiments.grasp_recovery.pilot import roster
for s in roster().values(): print(s["pair"], s["first"], s["second"])')
