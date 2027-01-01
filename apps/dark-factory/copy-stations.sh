#!/usr/bin/env bash
set -euo pipefail

# Copies the stations of one version, and the Python that they share, to where the archive has them.
#
#   copy-stations.sh FOLDER   writes FOLDER/stations/<station>/ and FOLDER/lib/, which must not be there yet
#
# The stations are the folders of src/stations/. Each finds lib/ three folders above its scripts/.

HERE="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
ORCA="$HERE/../../orca"
if [[ $# -ne 1 || -z "$1" ]]; then
  echo "usage: copy-stations.sh FOLDER" >&2
  exit 1
fi

copy() { # copy FROM TO [NAME...]: without what has one of these names
  local from="$1" to="$2" name
  shift 2
  local skip=(-name __pycache__ -o -name .DS_Store)
  for name in "$@"; do skip+=(-o -name "$name"); done
  mkdir "$to"
  # Without COPYFILE_DISABLE the tar of macOS adds a ._ file for each file with extended attributes.
  (cd "$from" && find . \( "${skip[@]}" \) -prune -o ! -type d -print | COPYFILE_DISABLE=1 tar -cf - -T -) | tar -xf - -C "$to"
}

mkdir -p "$1"
mkdir "$1/stations"
for station in "$HERE"/src/stations/*/; do
  station="$(basename "$station")"
  mkdir "$1/stations/$station"
  for part in scripts skills prompts; do
    from="$ORCA/automations/$station/$part"
    if [[ "$part" != prompts || -d "$from" ]]; then copy "$from" "$1/stations/$station/$part"; fi
  done
done
# These serve the Bot Config screen, the installer of Automations, and the setup of the report database.
copy "$ORCA/lib" "$1/lib" tests 'bot_config_*.py' automation_settings.py install.py setup_report_database.py
