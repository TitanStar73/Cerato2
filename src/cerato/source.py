"""
Get videos, songs, etc.
"""

import re
try:
    import yt_dlp
except ImportError:
    pass

import os

def _id_from_link(url: str) -> str:
    url = url.strip()
    match = re.search(r"(?:[?&]v=|youtu\.be/|/shorts/|/live/|/embed/)([\w-]{11})(?![\w-])", url)
    if match:
        return match.group(1)
    if re.fullmatch(r"[\w-]{11}", url):
        return url
    raise ValueError(f"Could not find a youtube video id in: {url!r}")


def _file_id(filepath):
    """Changes whenever the file is replaced or edited"""
    info = os.stat(filepath)
    return [os.path.abspath(filepath), info.st_size, info.st_mtime_ns]


class VideoLink():
    def __init__(self, url:str, video_id = None):
        self.url = url
        self.filepath = None
        self.video_id =video_id if video_id is not None else _id_from_link(url)
        self.title = None
        self.channel = None
        self.duration = None #None for livestreams
        self.views = None
        self.max_res = None

        #self._get_remaining_info()

    def _download(self, high_res = False):
        """
        Downloads self
        high_res: Keep false by default. Uses significantly more space.
        """
        format_str = "(bv*)+(ba[ext=m4a]/ba[ext=webm]/ba)/b" if high_res else "bv*[aspect_ratio<1][width<=480]+ba/b[aspect_ratio<1][width<=480]/bv*[height<=480]+ba/b[height<=480]/wv*+ba/w"

        url = f"https://www.youtube.com/watch?v={self.video_id}"
        resolution_identifier = "hr" if high_res else "480p"
        filepath = f"output_{resolution_identifier}_{self.video_id}.mp4"

        if os.path.exists(filepath):
            self.filepath = filepath
            return

        ydl_opts = {
            #"format": "bestvideo*+bestaudio/best",
            "format": format_str,
            "merge_output_format": "mp4",
            "outtmpl": filepath,
            "format_sort": ["hdr:SDR"], #HDR is preferred by default, but its colors look washed out once rendered
            "js_runtimes": {
                "node": {}
            },
        }
        
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])

        self.filepath = filepath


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


class VideoFile():
    def __init__(self, filepath:str):
        self.filepath = filepath
    def _download(self, high_res = False):
        pass



class AudioLink():
    """
    A youtube video where only the audio matters
    """
    def __init__(self, url:str, video_id = None):
        self.url = url
        self.filepath = None
        self.video_id = video_id if video_id is not None else _id_from_link(url)
        self.title = None
        self.channel = None
        self.duration = None #None for livestreams
        self.views = None
        self.max_bitrate = None #in kbps

        #self._get_remaining_info()

    def _download(self, high_res = False):
        """
        Downloads self as a .wav
        high_res: False is already good quality (~130kbps AAC on youtube). True takes the best audio available.
        Only changes which audio is downloaded, the .wav takes about the same space (~10MB per minute).
        """
        format_str = "ba/b" if high_res else "ba[ext=m4a]/ba/b"

        url = f"https://www.youtube.com/watch?v={self.video_id}"
        resolution_identifier = "hr" if high_res else "sd"
        filepath = f"output_audio_{resolution_identifier}_{self.video_id}.wav"
        
        if os.path.exists(filepath):
            self.filepath = filepath
            return

        ydl_opts = {
            "format": format_str,
            "outtmpl": f"output_audio_{resolution_identifier}_{self.video_id}.%(ext)s", #must stay %(ext)s, the .wav is only made after downloading
            "final_ext": "wav", #lets yt_dlp skip the download if the .wav already exists
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "wav"}],
            "js_runtimes": {
                "node": {}
            },
        }

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])

        self.filepath = filepath


    def _get_remaining_info(self):
        if None in [self.title, self.channel, self.duration, self.views, self.max_bitrate]:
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
                self.max_bitrate = self.max_bitrate if self.max_bitrate is not None else max(
                        (f["abr"] for f in info["formats"]
                        if f.get("acodec") != "none" and f.get("abr")),
                        default=None,
                    )


class AudioFile():
    def __init__(self, filepath:str):
        self.filepath = filepath

    def _download(self, high_res = False):
        pass


class SearchTool:
    def __init__(self):
        pass

    def search_videos(self, query: str, max_results: int = 10, min_views: int = 0) -> list[VideoLink]:
        """
        Searches youtube
        query: search text
        max_results: number of results to return
        min_views: skip anything with fewer views (also skips livestreams, they have no view count). Can return fewer than max_results
        Returns a list of VideoLink objects
        """
        ydl_opts = {
            "extract_flat": True, #only read the search page, don't open each video
            "quiet": True,
        }

        fetch_count = max_results * 5 if min_views else max_results #fetch extra, since some get skipped

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"ytsearch{fetch_count}:{query}", download=False)

        output = []
        for e in info["entries"]:
            if (e.get("view_count") or 0) < min_views:
                continue
            if len(output) == max_results:
                break

            output.append(VideoLink(url = e["url"], video_id = e["id"]))
            
            output[-1].title = e.get("title")
            output[-1].channel = e.get("channel")
            output[-1].duration = e.get("duration")
            output[-1].views = e.get("view_count")

        return output

    def search_audio(self, query: str, max_results: int = 10, min_views: int = 0) -> list[AudioLink]:
        """
        Searches youtube, for when only the audio matters
        query: search text
        max_results: number of results to return
        min_views: skip anything with fewer views (also skips livestreams, they have no view count). Can return fewer than max_results
        Returns a list of AudioLink objects
        """
        ydl_opts = {
            "extract_flat": True, #only read the search page, don't open each video
            "quiet": True,
        }

        fetch_count = max_results * 5 if min_views else max_results #fetch extra, since some get skipped

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"ytsearch{fetch_count}:{query}", download=False)

        output = []
        for e in info["entries"]:
            if (e.get("view_count") or 0) < min_views:
                continue
            if len(output) == max_results:
                break

            output.append(AudioLink(url = e["url"], video_id = e["id"]))

            output[-1].title = e.get("title")
            output[-1].channel = e.get("channel")
            output[-1].duration = e.get("duration")
            output[-1].views = e.get("view_count")

        return output