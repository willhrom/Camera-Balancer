import sys

if sys.version_info < (3, 9):
    sys.exit("PTZ Color Match needs Python 3.9 or newer.")
from ptzcolor.server import main

main(open_browser="--no-browser" not in sys.argv)
