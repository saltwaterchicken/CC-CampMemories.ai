"""CC Video Sherpa server app.

Runs in plain Docker on the NAS (Synology DSM, UGREEN UGOS, Unraid or any Linux box). It stores, indexes,
queues and wakes the Mac. It never transcodes, never runs AI, and only ever reads the footage.
"""

__version__ = "0.1.0"
API_VERSION = 1
