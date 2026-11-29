"""Stage the data trees that PyInstaller copies into desktop packages."""

import argparse
import shutil
from pathlib import Path


def ignore_workspace_metadata(directory, names):
    if '.mimosa' in names and (Path(directory) / '.mimosa').is_dir():
        return {'.mimosa'}
    return set()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()

    for relative in ('custom_backend', 'custom_frontend', 'coscreen/assets'):
        shutil.copytree(args.source / relative, args.destination / relative,
                        symlinks=True, ignore=ignore_workspace_metadata)
