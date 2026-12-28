"""
Stores rendered chunks, so that they can be reused by later renders
"""

import json
import os
import re

class ChunkCache:
    def __init__(self, folder = "chunk_cache", keep = 4):
        """
        - folder: Created if it doesn't exist. Each file in it is named after its hash
        - keep: Files get deleted once this many renders in a row don't use them. Previews and final renders are counted separately
        """
        self.folder = folder
        self.keep = keep
        self.index = os.path.join(folder, "index.json")
        os.makedirs(folder, exist_ok=True)

    def path(self, name):
        return os.path.join(self.folder, name)

    def has(self, name):
        return os.path.exists(self.path(name))

    def retire(self, used, preview):
        """Run once at the end of each render, with the names of the files it used"""
        try:
            with open(self.index) as f:
                index = json.load(f)
            renders, last_used = index["renders"], index["last_used"]
        except (OSError, ValueError, KeyError):
            renders, last_used = {}, {}

        kind = "preview" if preview else "final"
        renders[kind] = renders.get(kind, 0) + 1
        last_used.update({name: [kind, renders[kind]] for name in used})

        kept = {}
        for name in os.listdir(self.folder):
            if not re.fullmatch(r"[0-9a-f]{64}\.(mp4|m4a)", name):
                continue
            # files missing from the index are left over from a render that got interrupted, so count them as just used
            file_kind, last = last_used.get(name, [kind, renders[kind]])
            if renders.get(file_kind, 0) - last < self.keep:
                kept[name] = [file_kind, last]
            else:
                os.remove(self.path(name))

        # swap the new index in at the end, so that it is never half written
        with open(self.index + ".tmp", "w") as f:
            json.dump({"renders": renders, "last_used": kept}, f, indent=1)
        os.replace(self.index + ".tmp", self.index)
