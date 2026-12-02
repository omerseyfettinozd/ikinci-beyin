#!/usr/bin/env bash
# yakala'yı derle ve ~/.local/bin altına kur (Rust, yalnız std).
# Kısayol (Hyprland): bind = SUPER SHIFT, B, exec, ~/.local/bin/yakala
set -euo pipefail
cd "$(dirname "$0")"
cargo build --release --quiet
install -D -m 755 target/release/yakala "$HOME/.local/bin/yakala"
echo "kuruldu: ~/.local/bin/yakala"
