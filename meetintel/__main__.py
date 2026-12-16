import sys

from meetintel.config import init_dev

if __name__ == "__main__":
    if sys.argv[1:] == ["init-dev"]:
        init_dev()
    else:
        raise SystemExit("Usage: python -m meetintel init-dev")
