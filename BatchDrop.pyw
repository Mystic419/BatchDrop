"""Double-click to launch BatchDrop without a console."""
import sys
from desktop import main
from startup import FLAG

main(start_in_tray=sys.argv[1:]==[FLAG])
