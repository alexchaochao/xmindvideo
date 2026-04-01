#!/usr/bin/env bash
set -euo pipefail

# Install required system packages (if missing):
# ffmpeg, texlive-latex-extra, and manim build deps on Debian/Ubuntu
# Install required Python packages (if missing): manim

PYTHON_BIN="${PYTHON_BIN:-python3}"
PIP_BIN="${PIP_BIN:-pip3}"

has_cmd() {
  command -v "$1" >/dev/null 2>&1
}

pkg_installed_debian() {
  dpkg -s "$1" >/dev/null 2>&1
}

install_system_pkg_if_missing() {
  local pkg="$1"

  if has_cmd apt-get; then
    if pkg_installed_debian "$pkg"; then
      echo "[skip] system package already installed: $pkg"
    else
      echo "[install] system package: $pkg"
      sudo apt-get update
      sudo apt-get install -y "$pkg"
    fi
  else
    echo "[warn] apt-get not found. Please install '$pkg' manually for your distro."
  fi
}

python_pkg_installed() {
  local pkg="$1"
  "$PYTHON_BIN" - <<PYCODE
import importlib.metadata as md
try:
    md.version("$pkg")
except md.PackageNotFoundError:
    raise SystemExit(1)
raise SystemExit(0)
PYCODE
}

install_python_pkg_if_missing() {
  local pkg="$1"
  if python_pkg_installed "$pkg"; then
    echo "[skip] python package already installed: $pkg"
  else
    echo "[install] python package: $pkg"
    "$PIP_BIN" install "$pkg"
  fi
}

echo "==> Checking system dependencies"
install_system_pkg_if_missing ffmpeg
install_system_pkg_if_missing texlive-latex-extra
install_system_pkg_if_missing sox
install_system_pkg_if_missing pkg-config
install_system_pkg_if_missing libcairo2-dev
install_system_pkg_if_missing libpango1.0-dev
install_system_pkg_if_missing python3-dev
install_system_pkg_if_missing build-essential

echo "==> Checking Python dependencies"
install_python_pkg_if_missing manim

echo "All dependencies are ready."
