# SPDX-License-Identifier: MIT
"""Imported first by every test: the library on sys.path, and every path the
library uses moved into a private temporary directory (no /run, /var or
device access from the tests)."""
import atexit
import os
import shutil
import sys
import tempfile

LIB = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'lib')
TMP = tempfile.mkdtemp(prefix='omamobile-sit-test-')
atexit.register(shutil.rmtree, TMP, True)
os.environ.update({
    'OMAMOBILE_SIT_RUN': os.path.join(TMP, 'run'),
    'OMAMOBILE_SIT_STATE': os.path.join(TMP, 'state'),
    'OMAMOBILE_SIT_CONFIG': os.path.join(TMP, 'modem-sit.conf'),
    'OMAMOBILE_SIT_DEFAULTS': os.path.join(TMP, 'modem-sit.conf.d'),
    'OMAMOBILE_SIT_DEVICE': 'unix:' + os.path.join(TMP, 'ipc0'),
    'OMAMOBILE_SIT_ROUTER': 'unix:' + os.path.join(TMP, 'router'),
    'OMAMOBILE_SIT_BOOT': 'none',
    'OMAMOBILE_SIT_BACKLIGHT': os.path.join(TMP, 'backlight'),  # never the host's panel
    'OMAMOBILE_SIT_DRM': os.path.join(TMP, 'drm'),
    'OMAMOBILE_DOZE_RUN': os.path.join(TMP, 'doze-run'),
    'OMAMOBILE_DOZE_STATE': os.path.join(TMP, 'doze-state'),
    'OMAMOBILE_DOZE_SYSFS': os.path.join(TMP, 'sys'),
    'OMAMOBILE_DOZE_PROCFS': os.path.join(TMP, 'proc'),
    'OMAMOBILE_DOZE_USERS': os.path.join(TMP, 'users'),
})
os.makedirs(os.path.join(TMP, 'run'), mode=0o700)
if LIB not in sys.path:
    sys.path.insert(0, os.path.abspath(LIB))
