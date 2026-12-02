#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${ZEROINBOX_BOOTSTRAP_PYTHON:-python3}"
MODE="baremetal"
ENABLE=false
RUN_INIT=false

usage() {
    cat <<'EOF'
Usage: ./setup.sh [--baremetal] [--container] [--enable] [--init]

  --baremetal  create the local venv and install the user systemd service
  --container  install the rootless Quadlet symlink (does not pull an image)
  --enable     enable and start the bare-metal user service
  --init       run the interactive account initializer after installation
EOF
}

while (($#)); do
    case "$1" in
        --baremetal) MODE="baremetal" ;;
        --container) MODE="container" ;;
        --enable) ENABLE=true ;;
        --init) RUN_INIT=true ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

if [[ "$MODE" == "container" && "$ENABLE" == true ]]; then
    echo "Refusing to start a container from setup.sh; pull/rollout must use Smart1." >&2
    exit 2
fi

if [[ "$MODE" == "baremetal" ]]; then
    command -v "$PYTHON_BIN" >/dev/null 2>&1 || {
        echo "Python interpreter not found: $PYTHON_BIN" >&2
        exit 1
    }
    "$PYTHON_BIN" -m venv "$ROOT_DIR/.venv"
    "$ROOT_DIR/.venv/bin/python" -m pip install -r "$ROOT_DIR/requirements.txt"
fi

RUNTIME_DIR="${ZEROINBOX_RUNTIME_DIR:-$HOME/.config/zeroinbox}"
mkdir -p "$RUNTIME_DIR"

# The runtime environment is the only file systemd parses. config.sh is a
# repository helper/generator and is linked separately so it remains callable.
if [[ ! -e "$ROOT_DIR/.env" ]]; then
    cp "$ROOT_DIR/env.example" "$ROOT_DIR/.env"
    chmod 600 "$ROOT_DIR/.env"
fi
if [[ -L "$RUNTIME_DIR/zeroinbox.env" ]]; then
    ln -sfn "$ROOT_DIR/.env" "$RUNTIME_DIR/zeroinbox.env"
elif [[ ! -e "$RUNTIME_DIR/zeroinbox.env" ]]; then
    ln -s "$ROOT_DIR/.env" "$RUNTIME_DIR/zeroinbox.env"
fi
if [[ ! -e "$RUNTIME_DIR/config.sh" || -L "$RUNTIME_DIR/config.sh" ]]; then
    ln -sfn "$ROOT_DIR/config.sh" "$RUNTIME_DIR/config.sh"
fi

if [[ "$MODE" == "baremetal" ]]; then
    UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
    mkdir -p "$UNIT_DIR"
    sed "s|@ZEROINBOX_ROOT@|$ROOT_DIR|g" \
        "$ROOT_DIR/systemd/zeroinbox.service.in" > "$UNIT_DIR/zeroinbox.service"
    if command -v systemctl >/dev/null 2>&1; then
        systemctl --user daemon-reload
        if [[ "$ENABLE" == true ]]; then
            systemctl --user enable --now zeroinbox.service
        fi
    fi
    echo "Installed bare-metal service: $UNIT_DIR/zeroinbox.service"
else
    QUADLET_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/containers/systemd"
    mkdir -p "$QUADLET_DIR"
    ln -sfn "$ROOT_DIR/deploy/zeroinbox-container.container" "$QUADLET_DIR/zeroinbox-container.container"
    if command -v systemctl >/dev/null 2>&1; then
        systemctl --user daemon-reload
    fi
    echo "Installed Quadlet symlink: $QUADLET_DIR/zeroinbox-container.container"
    echo "Use the authorized Smart1 rollout before starting the container."
fi

if [[ "$RUN_INIT" == true ]]; then
    "$ROOT_DIR/ZEROINBOX_init.sh"
fi

echo "ZEROINBOX setup complete. Configure $ROOT_DIR/.env (mode 600) before starting the service."
