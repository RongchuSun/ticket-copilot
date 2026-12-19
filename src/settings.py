import os
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
if os.getenv('COPILOT_LOAD_DOTENV', '1') == '1':
    load_dotenv(ROOT / '.env', override=False)


@lru_cache
def config():
    with (ROOT / 'config.yaml').open() as f:
        return yaml.safe_load(f)


def db_path():
    return Path(os.getenv('BUSINESS_DB', str(ROOT / 'data/business.db'))).resolve()


def business_date():
    return os.getenv('BUSINESS_DATE') or datetime.now(ZoneInfo(os.getenv('BUSINESS_TIMEZONE', 'Asia/Shanghai'))).date().isoformat()
