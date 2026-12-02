#!/bin/sh
set -eu

if [ "${1:-}" = --help ] && [ "$#" -eq 1 ]; then
    printf '%s\n' 'Usage: ./install.sh' \
        'Install Vikram from this checkout without replacing an unrelated launcher.' \
        'Set VIKRAM_BIN_DIR to choose an alternate directory for the vikram command.'
    exit 0
fi
if [ "$#" -ne 0 ]; then
    printf '%s\n' 'Usage: ./install.sh (see --help)' >&2
    exit 2
fi
if ! command -v uv >/dev/null 2>&1; then
    printf '%s\n' 'uv is required. Install it from https://docs.astral.sh/uv/getting-started/installation/.' >&2
    exit 1
fi

project=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
data_home=${XDG_DATA_HOME:-"$HOME/.local/share"}
case "$data_home" in
    /*) ;;
    *) data_home="$HOME/.local/share" ;;
esac
data_dir="$data_home/vikram"
environment="$data_dir/cli-env"
bin_dir=${VIKRAM_BIN_DIR:-"$HOME/.local/bin"}
case "$bin_dir" in
    /*) ;;
    *) printf '%s\n' 'VIKRAM_BIN_DIR must be an absolute path.' >&2; exit 2 ;;
esac
launcher="$bin_dir/vikram"
target="$environment/bin/vikram"

if [ -L "$launcher" ] || [ -e "$launcher" ]; then
    if [ ! -L "$launcher" ] || [ "$(readlink "$launcher")" != "$target" ]; then
        printf '%s\n' "Will not replace existing launcher: $launcher" \
            'Set VIKRAM_BIN_DIR to an unused directory to install alongside it.' >&2
        exit 1
    fi
fi

mkdir -p "$data_dir/skills" "$bin_dir"
(
    unset VIRTUAL_ENV
    UV_PROJECT_ENVIRONMENT="$environment" uv sync --project "$project" --locked \
        --no-default-groups --no-editable --reinstall-package vikram
)
if [ ! -x "$target" ]; then
    printf '%s\n' "Installation did not produce an executable: $target" >&2
    exit 1
fi
if [ ! -L "$launcher" ]; then
    ln -s "$target" "$launcher"
fi
printf '%s\n' "Installed: $launcher" "Vikram skills: $data_dir/skills" \
    "Add $bin_dir to PATH if it is not already there."
