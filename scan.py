#!/usr/bin/env python3
"""
Directory Scanner - Scans everything inside a directory
Reports all files, empty files, and folder structure
"""

import os
import sys
import argparse
from pathlib import Path


def get_line_count(file_path):
    """Get total lines and non-empty lines of a file."""
    try:
        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
            lines = f.readlines()
            total_lines = len(lines)
            non_empty_lines = len([line for line in lines if line.strip()])
            return total_lines, non_empty_lines
    except PermissionError:
        return -1, -1
    except Exception:
        return -1, -1


def scan_everything(directory_path):
    """
    Scan EVERYTHING inside the given directory.
    Goes into every subfolder and scans every single file.
    """
    directory = Path(directory_path).resolve()

    if not directory.exists():
        print(f"\n❌ Error: '{directory_path}' does not exist.")
        sys.exit(1)

    if not directory.is_dir():
        print(f"\n❌ Error: '{directory_path}' is not a directory.")
        sys.exit(1)

    results = {
        'root': str(directory),
        'total_files': 0,
        'total_folders': 0,
        'empty_files': [],
        'non_empty_files': [],
        'skipped_files': [],
        'folder_stats': {}  # per folder file count
    }

    print(f"\n🔍 Scanning everything inside: {directory}")
    print("   Please wait...\n")

    # Walk through EVERY folder and subfolder
    for root, dirs, files in os.walk(directory):
        root_path = Path(root)

        # Count this folder
        if root_path != directory:
            results['total_folders'] += 1

        # Track per-folder stats
        folder_key = str(root_path)
        results['folder_stats'][folder_key] = {
            'path': folder_key,
            'relative': str(root_path.relative_to(directory)),
            'total': 0,
            'empty': 0,
            'non_empty': 0,
            'skipped': 0
        }

        # Sort files for clean output
        for filename in sorted(files):
            file_path = root_path / filename
            results['total_files'] += 1
            results['folder_stats'][folder_key]['total'] += 1

            total_lines, non_empty_lines = get_line_count(file_path)

            if total_lines == -1:
                # Permission denied or binary / unreadable
                results['skipped_files'].append({
                    'name': filename,
                    'path': str(file_path),
                    'relative': str(file_path.relative_to(directory)),
                    'folder': folder_key
                })
                results['folder_stats'][folder_key]['skipped'] += 1

            elif non_empty_lines == 0:
                # Empty file (zero lines of actual code/content)
                results['empty_files'].append({
                    'name': filename,
                    'path': str(file_path),
                    'relative': str(file_path.relative_to(directory)),
                    'folder': folder_key,
                    'total_lines': total_lines,
                    'size_bytes': file_path.stat().st_size
                })
                results['folder_stats'][folder_key]['empty'] += 1

            else:
                # Non-empty file
                results['non_empty_files'].append({
                    'name': filename,
                    'path': str(file_path),
                    'relative': str(file_path.relative_to(directory)),
                    'folder': folder_key,
                    'total_lines': total_lines,
                    'non_empty_lines': non_empty_lines
                })
                results['folder_stats'][folder_key]['non_empty'] += 1

    return results


def print_tree_structure(results):
    """Print folder-by-folder breakdown."""
    print("\n" + "=" * 70)
    print("📁 FOLDER BY FOLDER BREAKDOWN")
    print("=" * 70)

    for folder_key, stats in results['folder_stats'].items():
        rel = stats['relative']
        label = ". (root)" if rel == '.' else rel

        print(f"\n  📂 {label}")
        print(f"     ├── Total Files  : {stats['total']}")
        print(f"     ├── Non-Empty    : {stats['non_empty']}")
        print(f"     ├── Empty        : {stats['empty']}")
        if stats['skipped'] > 0:
            print(f"     └── Skipped      : {stats['skipped']}")
        else:
            print(f"     └── Skipped      : {stats['skipped']}")


def print_results(results, show_all=False):
    """Print full scan results."""

    # ── HEADER ──────────────────────────────────────────────────────────
    print("\n" + "=" * 70)
    print("📁  FULL DIRECTORY SCAN REPORT")
    print("=" * 70)
    print(f"  📂 Root Directory  : {results['root']}")
    print(f"  📁 Total Folders   : {results['total_folders']}")
    print(f"  📄 Total Files     : {results['total_files']}")
    print(f"  ✅ Non-Empty Files : {len(results['non_empty_files'])}")
    print(f"  🚫 Empty Files     : {len(results['empty_files'])}")
    if results['skipped_files']:
        print(f"  ⚠️  Skipped Files   : {len(results['skipped_files'])}")

    # ── FOLDER BREAKDOWN ─────────────────────────────────────────────────
    print_tree_structure(results)

    # ── EMPTY FILES ──────────────────────────────────────────────────────
    print("\n" + "=" * 70)
    print("🚫  EMPTY FILES  (Zero lines of code / content)")
    print("=" * 70)

    if results['empty_files']:
        for idx, f in enumerate(results['empty_files'], 1):
            print(f"\n  [{idx:03}] 📄 {f['name']}")
            print(f"         📍 Location  : {f['relative']}")
            print(f"         💾 Size      : {f['size_bytes']} bytes")
            print(f"         📝 Lines     : {f['total_lines']} (all blank/empty)")
    else:
        print("\n  ✅ No empty files found anywhere!")

    # ── ALL FILES (optional) ─────────────────────────────────────────────
    if show_all:
        print("\n" + "=" * 70)
        print("📋  ALL FILES WITH LINE COUNTS")
        print("=" * 70)

        all_files = results['empty_files'] + results['non_empty_files']
        all_files_sorted = sorted(all_files, key=lambda x: x['relative'])

        for idx, f in enumerate(all_files_sorted, 1):
            if f in results['empty_files']:
                status = "🚫 EMPTY"
                lines_info = "0 lines"
            else:
                status = "✅      "
                lines_info = f"{f['non_empty_lines']} lines ({f['total_lines']} total)"

            print(f"  [{idx:03}] {status}  {f['relative']}  —  {lines_info}")

    # ── SKIPPED FILES ────────────────────────────────────────────────────
    if results['skipped_files']:
        print("\n" + "=" * 70)
        print("⚠️   SKIPPED FILES  (Permission Denied / Unreadable)")
        print("=" * 70)
        for idx, f in enumerate(results['skipped_files'], 1):
            print(f"  [{idx:03}] ⚠️  {f['relative']}")

    # ── SUMMARY ──────────────────────────────────────────────────────────
    print("\n" + "=" * 70)
    print("📊  FINAL SUMMARY")
    print("=" * 70)

    total = results['total_files']
    empty = len(results['empty_files'])
    non_empty = len(results['non_empty_files'])
    skipped = len(results['skipped_files'])

    if total > 0:
        print(f"  Total Folders Scanned : {results['total_folders'] + 1}")
        print(f"  Total Files           : {total}")
        print(f"  Non-Empty Files       : {non_empty}  ({non_empty/total*100:.1f}%)")
        print(f"  Empty Files           : {empty}  ({empty/total*100:.1f}%)")
        if skipped:
            print(f"  Skipped Files         : {skipped}  ({skipped/total*100:.1f}%)")
    else:
        print("  ❌ No files found at all in this directory.")

    print("=" * 70 + "\n")


def main():
    parser = argparse.ArgumentParser(
        description='📁 Directory Scanner — Scans EVERYTHING inside a folder',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python scanner.py .                  → scan current directory (everything)
  python scanner.py ./myproject        → scan myproject folder (everything)
  python scanner.py /home/user/code    → scan absolute path (everything)
  python scanner.py . --show-all       → show every single file with line count
        """
    )

    parser.add_argument(
        'directory',
        nargs='?',
        default='.',
        help='Directory to scan — use . for current directory (default: .)'
    )

    parser.add_argument(
        '--show-all',
        action='store_true',
        help='Show every single file with its line count'
    )

    args = parser.parse_args()

    results = scan_everything(args.directory)
    print_results(results, show_all=args.show_all)


if __name__ == "__main__":
    main()