# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Child process of models.fetch: the only part of the engine that goes online.
Takes {repo: [file patterns]} as JSON and prints one JSON object per line."""
import json
import sys
import threading
import time

from huggingface_hub import snapshot_download
from huggingface_hub.utils import disable_progress_bars, tqdm

out = sys.stdout
lock = threading.Lock()
DISK, NETWORK = "huggingface_hub.snapshot_download", "huggingface_hub.snapshot_download.transfer"
seen = {DISK: 0, NETWORK: 0}                   # bytes of the current model
before = size = total = last = 0               # bytes of finished models, this one, all


def say(**kw):
    print(json.dumps(kw), file=out, flush=True)


class Meter(tqdm):
    """Draws nothing. Adds up the bytes of all files. Big files reach the disk in
    bursts, minutes apart, and known parts never cross the network: the count
    that is further along is the true one."""

    def __init__(self, *args, **kwargs):
        self.counts = kwargs.get("name")       # there is also a bar for the number of files
        super().__init__(*args, **kwargs)

    def update(self, n=1):
        global last
        if self.counts in seen:
            with lock:
                seen[self.counts] += n or 0    # negative when a file starts over
                if time.monotonic() - last > 0.25:
                    last = time.monotonic()
                    say(got=before + max(0, min(size, max(seen.values()))), total=total)
        return super().update(n)


def main():
    global before, size, total
    disable_progress_bars()
    repos = json.loads(sys.argv[1])
    sizes = {}
    for repo, files in repos.items():
        say(repo=repo)                         # named if this fails
        plan = snapshot_download(repo, allow_patterns=files or None, dry_run=True)
        sizes[repo] = sum(f.file_size or 0 for f in plan if f.will_download)
    total = sum(sizes.values())
    for repo, files in repos.items():
        say(repo=repo)
        size = sizes[repo]
        seen.update({DISK: 0, NETWORK: 0})
        snapshot_download(repo, allow_patterns=files or None, tqdm_class=Meter)
        before, size = before + size, 0
        say(have=repo, got=before, total=total)


if __name__ == "__main__":
    main()
