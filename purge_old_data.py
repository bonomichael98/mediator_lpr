"""
purge_old_data.py
-----------------
Deletes plate reads older than the retention period (default 14 days,
changeable in the admin UI).

The clean-up already runs automatically whenever process_video.py, the
user UI, or the admin UI starts, and hourly while process_video.py runs.
To make it happen even when nothing else is running, schedule this script
with Windows Task Scheduler to run once a day (steps are in README.md).

    python purge_old_data.py
"""

import config
import database

if __name__ == "__main__":
    database.init_db()
    removed = database.purge_old_reads()
    print(f"Removed {removed} plate read(s) older than "
          f"{config.get_retention_days()} days.")
