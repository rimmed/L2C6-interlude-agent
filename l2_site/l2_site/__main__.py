"""``python -m l2_site --config site.toml``"""

import argparse
import logging
from pathlib import Path

import uvicorn

from .api import Site, create_app
from .config import load


def main() -> None:
    p = argparse.ArgumentParser(description="The site that shows the servers and the characters (read only)")
    p.add_argument("--config", type=Path, default=Path("site.toml"))
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = load(args.config)
    uvicorn.run(create_app(Site(config)), host=config.host, port=config.port, access_log=False)


if __name__ == "__main__":
    main()
