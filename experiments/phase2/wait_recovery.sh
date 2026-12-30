#!/usr/bin/env bash
# Run from the repo root after recovery_controls. One private output tree per experiment.
set -euo pipefail
umask 077
: "${ROBOTWIN_PYTHON:?}" "${ROBOTWIN_ROOT:?}" "${OPENPI_PYTHON:?}" "${PI_CHECKPOINT:?}"
: "${LONG_B:?}" "${OBJECTS:?}" "${OUT:?}" "${START_BEFORE:?Unix timestamp required}"
[[ ${1:-} == --sim-write && $# == 1 && $START_BEFORE =~ ^[0-9]+$ ]] || exit 2
[[ -s "$OUT/controls/summary.json" ]]
exec 9>"$OUT/wait.lock"
flock -n 9 || exit 2
export CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=""
export OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1 JAX_PLATFORMS=cpu HF_HUB_OFFLINE=1
unset PYTHONPATH

check_window() {
  if [[ -e "$OUT/STOP" || $(date +%s) -ge $START_BEFORE ]]; then
    echo "$(date -Is) queue closed before $mode"
    exit 3
  fi
}

idle_gpu() {
  local pids free
  pids=$(nvidia-smi -i "$1" --query-compute-apps=pid --format=csv,noheader) || return 1
  free=$(nvidia-smi -i "$1" --query-gpu=memory.free --format=csv,noheader,nounits) || return 1
  [[ -z $pids && $free =~ ^[0-9]+$ && $free -gt 22000 ]]
}

wait_for_gpu() {
  local indices
  while true; do
    check_window
    indices=$(nvidia-smi --query-gpu=index --format=csv,noheader,nounits)
    for gpu in $indices; do
      [[ $gpu =~ ^[0-9]+$ ]] || exit 2
      if idle_gpu "$gpu"; then
        sleep 10
        check_window
        if idle_gpu "$gpu"; then return; fi
      fi
    done
    sleep 45
  done
}

echo "$(date -Is) start window ends at $(date -Is -d "@$START_BEFORE")"
for mode in recover open task; do
  args=(-m experiments.phase2.recovery --source "$LONG_B" --objects "$OBJECTS"
        --controls "$OUT/controls" --mode "$mode" --out "$OUT/$mode")
  if [[ ! -e "$OUT/$mode" && ! -e "$OUT/$mode.log" ]]; then
    echo "$(date -Is) waiting for $mode"
    wait_for_gpu
    echo "$(date -Is) starting $mode on GPU $gpu"
    (set -C
     CUDA_VISIBLE_DEVICES=$gpu nice -n 14 "$ROBOTWIN_PYTHON" "${args[@]}" \
       --checkpoint "$PI_CHECKPOINT" --sim-write > "$OUT/$mode.log" 2>&1)
  fi
  if [[ ! -s "$OUT/$mode/recovery.json" ]]; then
    echo "$(date -Is) incomplete $mode, refusing to restart"
    exit 4
  fi
  nice -n 14 "$ROBOTWIN_PYTHON" "${args[@]}" > /dev/null
  echo "$(date -Is) verified $mode"
done
(
  cd "$OUT"
  if [[ ! -e motion.sha256 ]]; then
    find recover open task -type f \( -name '*.json' -o -name '*.jsonl' -o -name '*.npz' -o -name STOP \) \
      | LC_ALL=C sort | xargs sha256sum > motion.sha256.tmp
    mv motion.sha256.tmp motion.sha256
  fi
  sha256sum -c --quiet motion.sha256
  sha256sum motion.sha256
)
echo "$(date -Is) complete"
