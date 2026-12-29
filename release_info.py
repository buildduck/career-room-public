"""One release identity shared by native app, skill and the live MCP process.

Only public verification keys and the reserved official repository are embedded.
Publishing the source tree does not publish a signed update feed.
Never put private signing keys or developer account tokens here.
"""
from pathlib import Path
import platform
import sys

VERSION = '0.13.0'
RELEASE_ID = 'careerroom-0.13.0'
RELEASE_SEQUENCE = 13000
UPDATER_VERSION = 1
CONTRACT_VERSION = 1
DATA_SCHEMA = 1
READ_SCHEMA_MIN = 1
READ_SCHEMA_MAX = 1
RELEASE_FILE = 'CAREERROOM_RELEASE.json'
UPDATE_FORMAT = 'career-room-update/1'
TRUSTED_UPDATE_KEYS = {'careerroom-release-2026-01': '7NU27MAn4Vz1vFniahgTHLCcLuhTt+PME/jSNs/uG/c='}  # Public verification key only
OFFICIAL_RELEASE_REPO = 'buildduck/career-room-public'
RELEASE_INDEX_BRANCH = 'updates'
RELEASE_INDEX_PATH = 'stable/release-index.json'
RELEASE_INDEX_SIGNATURE_PATH = 'stable/release-index-signature.json'


def metadata(kind='skill'):
    return dict(version=VERSION, release_id=RELEASE_ID, sequence=RELEASE_SEQUENCE,
                updater_version=UPDATER_VERSION, contract_version=CONTRACT_VERSION,
                data_schema=DATA_SCHEMA, read_schema_min=READ_SCHEMA_MIN,
                read_schema_max=READ_SCHEMA_MAX, kind=kind)


def runtime_identity():
    return dict(metadata('app' if getattr(sys, 'frozen', False) else 'skill'),
                runtime_path=str(Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve()),
                platform=sys.platform, machine=platform.machine())


def installation_root():
    """The loaded code location, not a DB pointer supplied by another process."""
    if getattr(sys,'frozen',False):
        executable=Path(sys.executable).resolve()
        return next((p for p in executable.parents if p.suffix=='.app'),executable.parent)
    runtime=Path(__file__).resolve()
    if runtime.parent.name=='runtime' and runtime.parent.parent.name=='scripts':
        return runtime.parents[2]
    return None  # Source checkouts have no replaceable native/skill installation.
