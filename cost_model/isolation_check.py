"""Check filesystem and credential isolation from inside the OpenShell guest."""

import errno
import json
import os
import platform
import stat
import sys
from pathlib import Path

MODEL = Path('/usr/local/lib/quoteguard/model.py')
CREDENTIAL_PREFIXES = ('OPENAI_', 'CHATGPT_', 'OPENCLAW_STATE_DIR',
                       'OPENCLAW_HOME', 'OPENCLAW_CONFIG_PATH')


def directory_absent(path):
    try:
        with os.scandir(path):
            return False
    except FileNotFoundError:
        return True
    except OSError:
        return False


def model_is_read_only(path):
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return False
    except OSError:
        return False
    try:
        fd = os.open(path, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        return error.errno in (errno.EACCES, errno.EPERM, errno.EROFS)
    os.close(fd)
    return False


def check(mac_home, mac_state):
    return {
        'linux': platform.system() == 'Linux',
        'mac_home_absent': directory_absent(mac_home),
        'openclaw_absent': all(directory_absent(path) for path in
                               (mac_state, Path('/sandbox/.openclaw'), Path.home() / '.openclaw')),
        'credential_variables_absent': not any(key.startswith(CREDENTIAL_PREFIXES) for key in os.environ),
        'model_read_only': model_is_read_only(MODEL),
    }


if __name__ == '__main__':
    if len(sys.argv) != 3 or not all(Path(value).is_absolute() for value in sys.argv[1:]):
        sys.exit('Expected the absolute Mac home and project state paths')
    results = check(*map(Path, sys.argv[1:]))
    print(json.dumps({'method': 'direct check, no model', 'checks': results}))
    sys.exit(0 if all(results.values()) else 1)
