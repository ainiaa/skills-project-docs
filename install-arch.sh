#!/usr/bin/env bash

# Compatibility command and shared link checks for Git installations.
same_install() {
  local target="$1" source="$2" resolved
  [[ -L "$target" ]] || return 1
  resolved="$(cd -P -- "$target" 2>/dev/null && pwd -P)" || return 1
  [[ "$resolved" == "$source" ]]
}

old_install() {
  local target="$1" source="$2" link parent suffix
  [[ -L "$target" ]] || return 1
  link="$(readlink "$target")"
  [[ "$link" == /* ]] || link="$(dirname "$target")/$link"
  # Resolve existing ancestors so owned links remain removable after source loss.
  parent="$(dirname "$link")"
  suffix="$(basename "$link")"
  while [[ ! -e "$parent" && ! -L "$parent" ]]; do
    suffix="$(basename "$parent")/$suffix"
    parent="$(dirname "$parent")"
  done
  parent="$(cd -P -- "$parent" 2>/dev/null && pwd -P)" || return 1
  [[ "$parent/$suffix" == "$source" ]]
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  set -euo pipefail
  source_dir="$(cd -P -- "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
  installer="$source_dir/scripts/install_diagram_skill.py"
  python_bin="${UNDERSTAND_PYTHON:-python3}"
  case "${1:-}" in
    ""|--install) exec "$python_bin" "$installer" --host codex --legacy-suite "$source_dir" ;;
    --doctor) exec "$python_bin" "$installer" --host codex --legacy-suite "$source_dir" --check ;;
    --uninstall) echo "Diagram is independently installed. Use the host Skill manager to remove it." ;;
    --help|-h) echo "Usage: bash install-arch.sh [--install|--doctor|--uninstall]" ;;
    *) echo "Usage: bash install-arch.sh [--install|--doctor|--uninstall]" >&2; exit 2 ;;
  esac
fi
