"""
Get videos, songs, etc.
"""

import re
import yt_dlp

def _id_from_link(url: str) -> str:
    url = url.strip()
    match = re.search(r"(?:[?&]v=|youtu\.be/|/shorts/|/live/|/embed/)([\w-]{11})(?![\w-])", url)
    if match:
        return match.group(1)
    if re.fullmatch(r"[\w-]{11}", url):
        return url
    raise ValueError(f"Could not find a youtube video id in: {url!r}")


class VideoLink:
    def __init__(self, url:str, video_id = None):
        self.url = url
        self.filepath = None
        self.video_id =video_id if video_id is not None else _id_from_link(url)
        self.title = None
        self.channel = None
        self.duration = None #None for livestreams
        self.views = None
        self.max_res = None

        self._get_remaining_info()



    def _download(self, high_res = False):
        """
        Downloads self
        high_res: Keep false by default. Uses significantly more space.
        """
        format_str = "(bv*)+(ba[ext=m4a]/ba[ext=webm]/ba)/b" if high_res else "bv*[height<=480]+ba/b[height<=480] / wv*+ba/w"
        url = f"https://www.youtube.com/watch?v={self.video_id}"
        resolution_identifier = "hr" if high_res else "480p"
        self.filepath = f"output_{resolution_identifier}_{self.video_id}.mp4"

        ydl_opts = {
            #"format": "bestvideo*+bestaudio/best",
            "format": format_str,
            "merge_output_format": "mp4",
            "outtmpl": self.filepath,
            "js_runtimes": {
                "node": {}
            },
        }
        
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])


    def _get_remaining_info(self):
        if None in [self.title, self.channel, self.duration, self.views, self.max_res]:
            ydl_opts = {
                "quiet": True,
                "js_runtimes": {"node": {}},
            }

            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(f"https://www.youtube.com/watch?v={self.video_id}", download=False)

                self.title = info.get("title") if self.title is None else self.title
                self.channel = info.get("channel") if self.channel is None else self.channel
                self.duration = info.get("duration") if self.duration is None else self.duration
                self.views = info.get("view_count") if self.views is None else self.views
                #self.upload_date = info.get("upload_date"),
                self.max_res = self.max_res if self.max_res is not None else max(
                        (min(f["width"], f["height"]) for f in info["formats"]
                        if f.get("vcodec") != "none" and f.get("width") and f.get("height")),
                        default=None,
                    )


class VideoFile:
    def __init__(self, filepath:str):
        self.filepath = filepath


class Video:
    def __init__(self, source):
        pattern = r"""(?:https?://|www\.)[^\s<>"']+(?<![.,;:!?])"""

        if re.fullmatch(pattern, source):
            self = VideoLink(source)
        else:
            self = VideoFile(source)


class SearchTool:
    def __init__(self):
        pass

    def search_videos(query: str, max_results: int = 10) -> list[VideoLink]:
        """
        Searches youtube
        query: search text
        max_results: number of results to return
        Returns a list of dicts with keys: id, url, title, channel, duration, views
        duration is in seconds, and is None for livestreams (filter these out before downloading)
        """
        ydl_opts = {
            "extract_flat": True, #only read the search page, don't open each video
            "quiet": True,
        }

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"ytsearch{max_results}:{query}", download=False)

        return [VideoLink(url = e["url"], video_id = e["id"]) for e in info["entries"]]
    