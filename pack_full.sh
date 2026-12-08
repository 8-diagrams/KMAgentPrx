#!/usr/bin/env bash
set -euo pipefail

# Build a complete deployable source package from Git-visible files.
# Usage:
#   ./pack_full.sh [output.tgz]
#   UPLOAD_TARGET=user@host:/remote/path/ ./pack_full.sh [output.tgz]
# Runtime .env files, credentials, databases, caches and macOS metadata are excluded.

project_name="KMAgentPrx"
package_meta=".kmagentprx-package"
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$repo_root"

timestamp="$(date -u +%Y%m%d-%H%M%S)"
output="${1:-dist/${project_name}-full-${timestamp}.tgz}"
case "$output" in
  /*) ;;
  *) output="$repo_root/$output" ;;
esac
mkdir -p "$(dirname "$output")"

stage="$(mktemp -d "${TMPDIR:-/tmp}/kmagentprx-pack.XXXXXX")"
trap 'rm -rf "$stage"' EXIT
package_root="$stage/$project_name"
mkdir -p "$package_root/$package_meta"
: > "$package_root/$package_meta/manifest.txt"

# Disable AppleDouble files and extended-attribute copies on macOS.
export COPYFILE_DISABLE=1
export COPY_EXTENDED_ATTRIBUTES_DISABLE=1

is_allowed() {
  case "$1" in
    Dockerfile|compose.yaml|docker-compose.yml|.dockerignore|.env.example|.gitignore|README.md|requirements.txt|task.md|pack_full.sh|pack_commit.sh) return 0 ;;
    app/*|docs/*|tests/*) return 0 ;;
    *) return 1 ;;
  esac
}

is_safe() {
  local path="$1" base="${1##*/}"
  case "$path" in
    */__pycache__/*|__pycache__/*|*/.pytest_cache/*|.pytest_cache/*|*/.DS_Store|.DS_Store|*/__MACOSX/*|__MACOSX/*|*/._*|._*|dist/*|data/*|.git/*|.venv/*) return 1 ;;
  esac
  # The example is the only environment file allowed in a package.
  [ "$base" = ".env.example" ] && return 0
  case "$base" in
    .env|.env.*|*.env|*.pem|*.key|*.p12|*.pfx|*.db|*.db-shm|*.db-wal|*.sqlite|*.sqlite3|credentials*|id_rsa*|id_ed25519*) return 1 ;;
  esac
  return 0
}

copy_file() {
  local path="$1"
  is_allowed "$path" || return 0
  is_safe "$path" || return 0
  [ -f "$path" ] || return 0
  [ ! -L "$path" ] || return 0
  mkdir -p "$package_root/$(dirname "$path")"
  cp -p "$path" "$package_root/$path"
  printf '%s\n' "$path" >> "$package_root/$package_meta/manifest.txt"
}

while IFS= read -r -d '' path; do
  copy_file "$path"
done < <(git ls-files -z --cached --others --exclude-standard)

sort -u "$package_root/$package_meta/manifest.txt" -o "$package_root/$package_meta/manifest.txt"
printf 'project=%s\ntype=full\ncreated_at_utc=%s\n' "$project_name" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$package_root/$package_meta/package-info.txt"

# Prevent tar from emitting com.apple.* PAX records.
if command -v xattr >/dev/null 2>&1; then
  xattr -cr "$package_root"
fi

tar_options=(-C "$stage" -czf "$output")
tar_help="$(tar --help 2>&1 || true)"
if [[ "$tar_help" == *"--no-xattrs"* ]]; then
  tar_options=(--no-xattrs "${tar_options[@]}")
fi
tar "${tar_options[@]}" "$project_name"

printf 'Project: %s\n' "$project_name"
printf 'Created: %s\n' "$output"
printf 'Files:   %s\n' "$(wc -l < "$package_root/$package_meta/manifest.txt" | tr -d ' ')"
printf 'SHA256:  '
if command -v shasum >/dev/null 2>&1; then
  shasum -a 256 "$output" | awk '{print $1}'
else
  sha256sum "$output" | awk '{print $1}'
fi

if [ -n "${UPLOAD_TARGET:-}" ]; then
  command -v scp >/dev/null 2>&1 || { printf 'error: scp is required for UPLOAD_TARGET\n' >&2; exit 3; }
  printf 'Uploading to: %s\n' "$UPLOAD_TARGET"
  scp -- "$output" "$UPLOAD_TARGET"
  printf 'Upload complete.\n'
fi
