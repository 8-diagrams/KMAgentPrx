#!/usr/bin/env bash
set -euo pipefail

# Build an overlay package containing files added/changed by one Git commit.
# Usage:
#   ./pack_commit.sh [commit-ref] [output.tgz]
#   UPLOAD_TARGET=user@host:/remote/path/ ./pack_commit.sh [commit-ref] [output.tgz]
# Deleted paths are listed for manual review and are never deleted remotely.

project_name="KMAgentPrx"
package_meta=".kmagentprx-package"
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$repo_root"

ref="${1:-HEAD}"
if ! git rev-parse --verify "${ref}^{commit}" >/dev/null 2>&1; then
  printf 'error: %s is not a commit. Create the first Git commit, then run this script.\n' "$ref" >&2
  exit 2
fi

commit="$(git rev-parse "${ref}^{commit}")"
short_commit="$(git rev-parse --short=12 "$commit")"
timestamp="$(date -u +%Y%m%d-%H%M%S)"
output="${2:-dist/${project_name}-commit-${short_commit}-${timestamp}.tgz}"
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
: > "$package_root/$package_meta/deleted-files.txt"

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
  [ "$base" = ".env.example" ] && return 0
  case "$base" in
    .env|.env.*|*.env|*.pem|*.key|*.p12|*.pfx|*.db|*.db-shm|*.db-wal|*.sqlite|*.sqlite3|credentials*|id_rsa*|id_ed25519*) return 1 ;;
  esac
  return 0
}

extract_from_commit() {
  local path="$1" mode
  is_allowed "$path" || return 0
  is_safe "$path" || return 0
  git cat-file -e "$commit:$path" 2>/dev/null || return 0
  mode="$(git ls-tree "$commit" -- "$path" | awk 'NR==1 {print $1}')"
  [ "$mode" = "120000" ] && return 0
  mkdir -p "$package_root/$(dirname "$path")"
  git show "$commit:$path" > "$package_root/$path"
  [ "$mode" = "100755" ] && chmod 0755 "$package_root/$path"
  printf '%s\n' "$path" >> "$package_root/$package_meta/manifest.txt"
}

if base_commit="$(git rev-parse "${commit}^" 2>/dev/null)"; then
  changed_command=(git diff --name-only --diff-filter=ACMRT -z "$base_commit" "$commit")
  deleted_command=(git diff --name-only --diff-filter=D -z "$base_commit" "$commit")
else
  base_commit="ROOT"
  changed_command=(git diff-tree --root --no-commit-id --name-only --diff-filter=ACMRT -r -z "$commit")
  deleted_command=(git diff-tree --root --no-commit-id --name-only --diff-filter=D -r -z "$commit")
fi

while IFS= read -r -d '' path; do
  extract_from_commit "$path"
done < <("${changed_command[@]}")

while IFS= read -r -d '' path; do
  if is_allowed "$path" && is_safe "$path"; then
    printf '%s\n' "$path" >> "$package_root/$package_meta/deleted-files.txt"
  fi
done < <("${deleted_command[@]}")

sort -u "$package_root/$package_meta/manifest.txt" -o "$package_root/$package_meta/manifest.txt"
sort -u "$package_root/$package_meta/deleted-files.txt" -o "$package_root/$package_meta/deleted-files.txt"
printf 'project=%s\ntype=commit\ncommit=%s\nbase=%s\ncreated_at_utc=%s\n' "$project_name" "$commit" "$base_commit" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$package_root/$package_meta/package-info.txt"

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
printf 'Commit:  %s\n' "$commit"
printf 'Files:   %s\n' "$(wc -l < "$package_root/$package_meta/manifest.txt" | tr -d ' ')"
printf 'Deleted: %s (review %s/deleted-files.txt; no automatic deletion)\n' "$(wc -l < "$package_root/$package_meta/deleted-files.txt" | tr -d ' ')" "$package_meta"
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
